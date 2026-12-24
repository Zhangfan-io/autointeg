from __future__ import annotations

import random
from pathlib import Path

from autointeg.analysis.config_elaborate import elaborate_config
from autointeg.analysis.netlist import EndpointKey, flatten_design
from autointeg.codegen.verilog import render_module
from autointeg.diagnostics import DiagSink
from autointeg.frontends.config_parser import parse_config_file
from autointeg.frontends.rtl_frontend import parse_rtl_files

LEAF_RTL = """module leafA #(parameter W = 8) (
    input  wire [W-1:0] a,
    input  wire [W-1:0] b,
    output wire [W-1:0] y,
    inout  wire [1:0] pad
);
endmodule

module leafB (
    input  wire [7:4] a,
    output wire [7:4] y,
    inout  wire [1:0] pad
);
endmodule
"""


def _lit(width: int, value: int) -> tuple[str, list[tuple]]:
    bits = "".join(str((value >> i) & 1) for i in reversed(range(width)))
    return f"{width}'b{bits}", [("const", (value >> i) & 1) for i in range(width)]


def _gen_expr(rng: random.Random, name: str, width: int, lsb: int) -> tuple[str, list[tuple]]:
    """Generate a width-matched expression over top input `name` (declared range [lsb+width-1:lsb]).
    Returns (verilog_text, expected canonical terms LSB-first for target normalized bits 0..width-1).
    """
    def src(i: int) -> tuple:
        return ("src", EndpointKey("top", "", name, i))

    ref = f"top.{name}"
    kinds = ["direct", "invert", "const"]
    if width >= 2:
        kinds += ["concat", "concat"]
    if any(width % d == 0 and width // d >= 2 for d in range(1, width)):
        kinds += ["replicate"]
    kind = rng.choice(kinds)
    if kind == "direct":
        return ref, [src(i) for i in range(width)]
    if kind == "invert":
        return f"~{ref}", [("op", "~", (src(i),)) for i in range(width)]
    if kind == "const":
        val = rng.randrange(1 << width)
        return _lit(width, val)  # type: ignore[return-value]
    if kind == "replicate":
        divs = [d for d in range(1, width) if width % d == 0 and width // d >= 2]
        d = rng.choice(divs)
        count = width // d
        start = rng.randrange(0, width - d + 1)
        lo_decl = lsb + start
        hi_decl = lo_decl + d - 1
        piece = ref if (d == width and start == 0) else (f"{ref}[{hi_decl}]" if d == 1 else f"{ref}[{hi_decl}:{lo_decl}]")
        inner_bits = [src(start + i) for i in range(d)]
        return f"{{{count}{{{piece}}}}}", inner_bits * count
    # concat of 2..3 chunks
    nchunks = rng.randint(2, min(3, width))
    cuts = sorted(rng.sample(range(1, width), nchunks - 1)) if nchunks > 1 and width > 1 else []
    bounds = [0] + cuts + [width]
    chunks_msb = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        cw = b - a
        if rng.random() < 0.55 or cw > width:
            # slice of signal: random 0-based normalized start (MSB chunk cut independent in generated expr)
            start = rng.randrange(0, width - cw + 1)
            lo_decl = lsb + start
            hi_decl = lo_decl + cw - 1
            s = ref if (cw == width and start == 0) else (f"{ref}[{hi_decl}]" if cw == 1 else f"{ref}[{hi_decl}:{lo_decl}]")
            bits = [src(start + i) for i in range(cw)]
        else:
            s, bits = _lit(cw, rng.randrange(1 << cw))
        chunks_msb.append((s, bits))
    text = "{" + ", ".join(s for s, _ in chunks_msb) + "}"
    bits_lsb = []
    for _, bits in reversed(chunks_msb):
        bits_lsb.extend(bits)
    assert len(bits_lsb) == width
    return text, bits_lsb


def _generate_design(seed: int, tmp_path: Path):
    rng = random.Random(seed)
    n = rng.randint(2, 4)
    layout = rng.choice([0, 1, 2])
    # decide module types and paths
    leaves = []
    for k in range(n):
        mtype = "leafA" if (k < 2 or rng.random() < 0.5) else "leafB"
        leaves.append({"name": f"leaf{k}", "type": mtype, "path": ("leaf" + str(k),)})
    if layout == 0:
        pass
    elif layout == 1 and n >= 2:
        leaves[0]["path"] = ("u_w1", "u_w2", leaves[0]["name"])
        leaves[1]["path"] = ("u_w1", leaves[1]["name"])
        for k in range(2, n):
            leaves[k]["path"] = (leaves[k]["name"],)
    else:
        leaves[0]["path"] = ("u_w1", "u_w2", leaves[0]["name"])
        for k in range(1, n):
            leaves[k]["path"] = ("u_w1", leaves[k]["name"])

    top_ports = ["    input  [1:0] mode;"]
    conns = []
    expected_inputs: dict[tuple[str, str], list[tuple]] = {}
    expected_outputs: dict[str, list[tuple]] = {}
    expected_leaf_params: dict[str, int] = {}
    leaf_meta = {}

    for k, lf in enumerate(leaves):
        path = lf["path"]
        path_str = ".".join(path)
        if lf["type"] == "leafA":
            w = rng.randint(1, 6)
            expected_leaf_params[path_str] = w
            lf["w"] = w
            lf["ports"] = {"a": w, "b": w, "y": w, "pad": 2}
            # top ports
            for pname, pwidth in (("a", w), ("b", w), ("ya", w)):
                rng_dec = rng.getrandbits(pwidth * 2)  # random value for initial/comment? not used
            top_ports.append(f"    input  [{w-1}:0] ia{k};")
            top_ports.append(f"    input  [{w-1}:0] ib{k};")
            top_ports.append(f"    output [{w-1}:0] ya{k};")
            # inputs
            txt_a, bits_a = _gen_expr(rng, f"ia{k}", w, 0)
            conns.append(f"    {path_str}.a = {txt_a};")
            expected_inputs[(path_str, "a")] = bits_a
            txt_b, bits_b = _gen_expr(rng, f"ib{k}", w, 0)
            if rng.random() < 0.2:
                conns.append(f"    {path_str}.b = mode;")  # width mismatch would be error if w!=2; avoid
                conns.pop()
            conns.append(f"    {path_str}.b = {txt_b};")
            expected_inputs[(path_str, "b")] = bits_b
            # output
            if rng.random() < 0.5:
                conns.append(f"    top.ya{k} = {path_str}.y;")
                expected_outputs[f"ya{k}"] = [("src", EndpointKey("leaf", path_str, "y", i)) for i in range(w)]
            else:
                conns.append(f"    top.ya{k} = ~{path_str}.y;")
                expected_outputs[f"ya{k}"] = [("op", "~", (("src", EndpointKey("leaf", path_str, "y", i)),)) for i in range(w)]
            # inout
            conns.append(f"    {path_str}.pad = top.gpio;")
            leaf_meta[path_str] = lf
        else:
            lf["w"] = 4
            lf["ports"] = {"a": 4, "b": 4, "y": 4, "pad": 2}
            top_ports.append(f"    input  [7:4] ia{k};")
            top_ports.append(f"    output [7:4] ya{k};")
            txt_a, bits_a = _gen_expr(rng, f"ia{k}", 4, 4)
            conns.append(f"    {path_str}.a = {txt_a};")
            expected_inputs[(path_str, "a")] = bits_a
            if rng.random() < 0.5:
                conns.append(f"    top.ya{k} = {path_str}.y;")
                expected_outputs[f"ya{k}"] = [("src", EndpointKey("leaf", path_str, "y", i)) for i in range(4)]
            else:
                conns.append(f"    top.ya{k} = ~{path_str}.y;")
                expected_outputs[f"ya{k}"] = [("op", "~", (("src", EndpointKey("leaf", path_str, "y", i)),)) for i in range(4)]
            conns.append(f"    {path_str}.pad = top.gpio;")
            leaf_meta[path_str] = lf

    top_ports.append("    inout  [1:0] gpio;")

    # hierarchy text
    def node_text(lf):
        name = lf["name"]
        if lf["type"] == "leafA":
            param = f" (W = {lf['w']})"
        else:
            param = ""
        return f"{name} : {lf['type']}{param};"

    if layout == 0:
        hier_lines = ["        " + node_text(lf) for lf in leaves]
    elif layout == 1 and n >= 2:
        hier_lines = [
            "        u_w1 : Wrap1 {",
            "            u_w2 : Wrap2 {",
            "                " + node_text(leaves[0]),
            "            }",
            "            " + node_text(leaves[1]),
            "        }",
        ] + ["        " + node_text(lf) for lf in leaves[2:]]
    else:
        inner = ["        u_w1 : Wrap1 {", "            u_w2 : Wrap2 {", "                " + node_text(leaves[0]), "            }"]
        inner += ["            " + node_text(lf) for lf in leaves[1:]]
        inner.append("        }")
        hier_lines = inner

    cfg_text = "project rand\nrtl { file \"leaf.v\" }\n"
    cfg_text += "top u_top : Top {\n" + "\n".join(top_ports) + "\n}\n"
    cfg_text += "hierarchy {\n" + "\n".join(hier_lines) + "\n}\n"
    cfg_text += "connections {\n" + "\n".join(conns) + "\n}\n"
    (tmp_path / "leaf.v").write_text(LEAF_RTL, encoding="utf-8")
    (tmp_path / "project.cfg").write_text(cfg_text, encoding="utf-8")
    return cfg_text, leaves, expected_inputs, expected_outputs, expected_leaf_params


def test_randomized_configs_build_compile_and_match_reference(tmp_path: Path):
    import pyslang
    from pyslang.syntax import SyntaxTree
    from pyslang.ast import Compilation

    for seed in range(24):
        case_dir = tmp_path / f"s{seed}"
        case_dir.mkdir()
        cfg_text, leaves, exp_inputs, exp_outputs, exp_params = _generate_design(seed, case_dir)
        cfg, cdiags = parse_config_file(case_dir / "project.cfg", root=case_dir)
        assert cdiags == [], (seed, [d.format() for d in cdiags], cfg_text)
        rtl, rdiags = parse_rtl_files([(case_dir / "leaf.v", False)], case_dir, sink=DiagSink())
        assert rdiags == [], (seed, [d.format() for d in rdiags])
        elab = elaborate_config(cfg, rtl, sink=DiagSink())
        errs = [d for d in elab.diagnostics if d.severity.value == "error"]
        assert not errs, (seed, [d.format() for d in errs], cfg_text)
        # random generator may leave some top ports deliberately unused; those are grouped warnings only
        assert not [d for d in elab.diagnostics
                    if d.severity.value == "warning" and d.code != "W_UNUSED_TOP_PORT"], (seed, [d.format() for d in elab.diagnostics])
        generated_texts = {}
        for mod in elab.wrapper_modules.values():
            txt = render_module(mod)
            generated_texts[mod.name] = txt
            # generated Verilog syntax check
            from autointeg.frontends.rtl_frontend import parse_rtl_text
            from autointeg.source import LineMap
            gm, gd = parse_rtl_text(txt, LineMap(txt, mod.name + ".v"), parse_body=True, sink=DiagSink())
            assert not [d for d in gd if d.severity.value == "error"], (seed, mod.name, [d.format() for d in gd], txt)
        # semantic compile with pyslang: leaf RTL + all generated wrappers
        sm = pyslang.SourceManager()
        comp = Compilation()
        comp.addSyntaxTree(SyntaxTree.fromText(LEAF_RTL, sm, name="leaf.v", path="leaf.v"))
        for name, txt in generated_texts.items():
            comp.addSyntaxTree(SyntaxTree.fromText(txt, sm, name=name + ".v", path=name + ".v"))
        sem_errors = [str(d.code) for d in comp.getAllDiagnostics() if d.isError()]
        assert sem_errors == [], (seed, sem_errors, generated_texts)
        # flattened semantics vs independent reference expectations
        modules = dict(rtl.modules)
        wnames = set()
        for mod in elab.wrapper_modules.values():
            modules[mod.name] = mod
            wnames.add(mod.name)
        flat = flatten_design(modules, wnames, "Top", sink=DiagSink())
        assert not [d for d in flat.diagnostics if d.severity.value == "error"], (seed, [d.format() for d in flat.diagnostics])
        for path, lf in ((k, v) for k, v in exp_params.items()):
            assert flat.leaf_instances[path].params.get("W") == lf, (seed, path, flat.leaf_instances[path].params)
        for (path, port), expected in exp_inputs.items():
            w = len(expected)
            actual = [flat.sink_drivers.get(EndpointKey("leaf", path, port, i)) for i in range(w)]
            assert actual == expected, (seed, path, port, actual, expected)
        for port, expected in exp_outputs.items():
            w = len(expected)
            actual = [flat.sink_drivers.get(EndpointKey("top", "", port, i)) for i in range(w)]
            assert actual == expected, (seed, port, actual, expected)
        # all inout pads share the top.gpio nets bit-wise
        for b in range(2):
            grp = None
            for g in flat.inout_groups:
                if EndpointKey("top", "", "gpio", b) in g:
                    grp = set(g)
                    break
            assert grp is not None, (seed, b)
            assert EndpointKey("top", "", "gpio", b) in grp
            for lf in leaves:
                path_str = ".".join(lf["path"])
                assert EndpointKey("leaf", path_str, "pad", b) in grp, (seed, path_str, b)
        # structural wrapper module names exist
        names = {m.name for m in elab.wrapper_modules.values()}
        assert "Top" in names
        if any(len(lf["path"]) > 1 for lf in leaves):
            assert "Wrap1" in names
        if any(len(lf["path"]) > 2 for lf in leaves):
            assert "Wrap2" in names
