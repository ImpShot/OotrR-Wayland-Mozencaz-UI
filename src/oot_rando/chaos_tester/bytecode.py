"""Live ``Logic`` AST-to-RPN Bytecode Compiler & Reference Parity Verifier.

Inspects a prepared ``FillContext`` (from ``full_randomizer.prepare``) and compiles
100% of its live ``Logic`` rules (via ``oot_rando.logic.rules._RULE_FUNCTIONS``) into
flat 32-bit RPN bytecode arrays + integer graph tables ready for the native RTX 5080
CUDA ``sm_120`` solver.

Because it compiles directly from the live ``Logic`` object produced by Python, any
code edit to ``rules.py``, ``remake.json``, ``helpers.json``, ``forging.py``, or
``soul_adapter.py`` is immediately reflected on the GPU with zero logic drift.
"""
from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
import struct
from typing import Any

from oot_rando.logic import rules as rules_mod
from oot_rando.logic.rules import MEDALLIONS, REGION_MEMBER, STONES, split_age_member
from oot_rando.randomizer.full_randomizer import CASTLE_JUNK, is_trap_item, vname

# 32-bit RPN instruction packing:
# bits [0..7]   : opcode (uint8)
# bits [8..19]  : arg_a  (uint12, 0..4095 — item_id or region_id)
# bits [20..31] : arg_b  (uint12, 0..4095 — threshold count or sub_prog_id)
OP_CONST_FALSE = 0
OP_CONST_TRUE = 1
OP_NOT = 2
OP_AND = 3
OP_OR = 4
OP_ITEM_GTE = 5       # inv[arg_a] >= arg_b
OP_IS_AGE = 6         # age == arg_a (0=child, 1=adult)
OP_TOD = 7            # tod[age] != 0
OP_HAS_BOTTLE = 8     # any bottle in inv >= 1
OP_HEARTS_GTE = 9     # 3 + inv[hc] + (inv[poh] + inv[poh_tcg]) // 4 >= arg_b
OP_STONES_GTE = 10    # stones count >= arg_b
OP_MEDALLIONS_GTE = 11  # medallions count >= arg_b
OP_REWARDS_GTE = 12   # stones + medallions count >= arg_b
OP_AT_REGION = 13     # (reached[0][arg_a] && eval(arg_b, 0)) || (reached[1][arg_a] && eval(arg_b, 1))
OP_JZ_KEEP = 14       # if stack[-1] == False: pc += arg_24; else: stack.pop()
OP_JNZ_KEEP = 15      # if stack[-1] == True:  pc += arg_24; else: stack.pop()

NONE_ITEM = 0xFFFF

# Virtual member kinds
VMEM_VRULE = 0        # virtual_rule index (arg0 = rule_prog_id)
VMEM_SOULS = 1        # slice of soul item IDs in soul_req_pool [arg0 .. arg0 + arg1)
VMEM_REGION = 2       # arg0 = region_id, arg1 = age_filter (0=child, 1=adult, 2=either)
VMEM_APLOC = 3        # slice of (region_id, prog_id) in aploc_rule_pool [arg0 .. arg0 + arg1), arg2 = age_filter


def pack_inst(op: int, arg_a: int = 0, arg_b: int = 0) -> int:
    if not (0 <= op <= 0xFF and 0 <= arg_a <= 0xFFF and 0 <= arg_b <= 0xFFF):
        raise ValueError(f"Instruction operand out of 12-bit range: op={op}, a={arg_a}, b={arg_b}")
    return (op & 0xFF) | ((arg_a & 0xFFF) << 8) | ((arg_b & 0xFFF) << 20)


def pack_jump(op: int, delta_pc: int) -> int:
    if not (0 <= delta_pc <= 0xFFFFFF):
        raise ValueError(f"Jump offset out of 24-bit range: {delta_pc}")
    return (op & 0xFF) | ((delta_pc & 0xFFFFFF) << 8)


def _fold_bool_ast(node: ast.AST) -> ast.AST:
    """Eliminate dead constant boolean branches (e.g. ``not False``, ``False and X``, ``True or X``)."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        sub = _fold_bool_ast(node.operand)
        if isinstance(sub, ast.Constant) and isinstance(sub.value, bool):
            return ast.Constant(not sub.value)
        return ast.UnaryOp(op=ast.Not(), operand=sub)
    if isinstance(node, ast.BoolOp):
        is_and = isinstance(node.op, ast.And)
        folded_vals: list[ast.AST] = []
        for raw_v in node.values:
            fv = _fold_bool_ast(raw_v)
            if isinstance(fv, ast.Constant) and isinstance(fv.value, bool):
                if is_and:
                    if fv.value is False:
                        return ast.Constant(False)
                    continue  # True in AND is identity
                else:
                    if fv.value is True:
                        return ast.Constant(True)
                    continue  # False in OR is identity
            folded_vals.append(fv)
        if not folded_vals:
            return ast.Constant(True if is_and else False)
        if len(folded_vals) == 1:
            return folded_vals[0]
        return ast.BoolOp(op=node.op, values=folded_vals)
    return node


@dataclass
class CompiledArchetype:
    """Flat integer tables describing one complete ``FillContext`` for CUDA execution."""
    archetype_id: int
    seed_key_template: str
    options: dict[str, Any]
    open_forest: bool
    subtag: str

    # Symbol tables (for decoding GPU anomalies back to human names)
    item_names: list[str]
    region_names: list[str]
    place_names: list[str]         # All locations in ``placements`` (base + virtual + virtual_rules)
    logic_loc_gids: list[str]      # ``c.logic_locations`` (group IDs)

    # Special item IDs
    root_region_id: int
    triforce_id: int
    time_travel_id: int
    heart_container_id: int
    poh_id: int
    poh_tcg_id: int
    bottle_ids: list[int]
    stone_ids: list[int]
    medallion_ids: list[int]
    soul_ids: list[int]
    door_goal_ids: list[int]
    check_child_door: bool
    full_accessibility: bool

    # Bundles: (trigger_item_id, target_item_id, count)
    bundles: list[tuple[int, int, int]]
    # Starting inventory counts (length == len(item_names))
    starting_counts: list[int]

    # Region graph
    time_region_flags: list[int]   # 0/1 per region
    exit_offsets: list[int]        # len = num_regions + 1
    exit_targets: list[int]
    exit_progs: list[int]

    event_offsets: list[int]       # len = num_regions + 1
    event_items: list[int]
    event_progs: list[int]

    # Base AP locations attached to regions that exist in ``placements``
    reg_loc_offsets: list[int]     # len = num_regions + 1
    reg_loc_place_ids: list[int]
    reg_loc_progs: list[int]

    # Virtual members deduplicated across all ``logic.virtual`` entries in ``placements``
    vmem_kinds: list[int]
    vmem_arg0: list[int]
    vmem_arg1: list[int]
    vmem_arg2: list[int]
    soul_req_pool: list[int]
    aploc_rule_regs: list[int]
    aploc_rule_progs: list[int]

    # Virtual locations in ``placements``
    virt_place_ids: list[int]
    virt_mem_offsets: list[int]    # len = len(virt_place_ids) + 1
    virt_mem_indices: list[int]

    # Virtual rules (e.g. Craft|<recipe>) in ``placements``
    vrule_place_ids: list[int]
    vrule_progs: list[int]

    # Base item at each place_id (NONE_ITEM if empty or a shuffled logic_location)
    base_place_items: list[int]
    # Mapping from logic_loc index [0..num_logic_locs) -> place_id in [0..num_places)
    logic_loc_place_ids: list[int]

    # Assumed-fill tables on logic_locations [0..num_logic_locs)
    # Bitset words per mask: ceil(num_logic_locs / 32)
    mask_words: int
    trap_loc_mask: list[int]       # mask_words uint32
    castle_junk_indices: list[int]
    castle_junk_item_id: int
    total_traps: int
    non_prog_rd_items: list[int]   # restricted dungeon items outside progression (maps/compasses)
    non_prog_rd_elig_masks: list[int]  # len(non_prog_rd_items) * mask_words (over logic_locations)
    non_prog_rd_nonlogic_cap: list[int]  # how many non-logic shuffled chests can absorb this item

    # Progression items to place
    prog_items: list[int]          # length = len(c.progression), with duplicates
    unique_prog_items: list[int]
    unique_prog_elig_masks: list[int]     # len(unique_prog_items) * mask_words
    unique_prog_witness_masks: list[int]  # len(unique_prog_items) * mask_words
    unique_prog_restricted: list[int]     # 0/1 per unique_prog_item
    unique_prog_elig_len: list[int]
    unique_prog_witness_len: list[int]

    # RPN bytecode program pool
    prog_offsets: list[int]
    prog_lengths: list[int]
    rpn_stream: list[int]

    def estimated_ram_bytes(self) -> int:
        ints = (
            len(self.rpn_stream)
            + len(self.prog_offsets) * 2
            + len(self.virt_mem_indices)
            + len(self.unique_prog_elig_masks) * 2
            + len(self.base_place_items) * 2
            + 1024
        )
        return ints * 4 + len(self.item_names) * 48 + len(self.place_names) * 56


def _build_reverse_rule_map() -> dict[Any, str]:
    return {fn: src for src, fn in rules_mod._RULE_FUNCTIONS.items()}


def compile_fill_context(
    c: Any,
    archetype_id: int = 0,
    seed_key_template: str = "arch-0",
    subtag: str = "universal",
) -> CompiledArchetype:
    """Compile a ``FillContext`` from ``full_randomizer.prepare`` into a ``CompiledArchetype``."""
    logic = c.logic
    rev_rules = _build_reverse_rule_map()

    # 1. Build complete item + event symbol table
    item_set: set[str] = {
        "Triforce",
        "Time Travel",
        "Heart Container",
        "Piece of Heart",
        "Piece of Heart (Treasure Chest Game)",
        CASTLE_JUNK,
        *STONES,
        *MEDALLIONS,
        *logic.bottles,
        *logic.referenced,
        *c.souls["items"],
        *c.starting.keys(),
        *c.progression,
        *c.pool,
    }
    for b_src, (b_dst, _) in logic.bundles.items():
        item_set.add(b_src)
        item_set.add(b_dst)
    for reg_data in logic.regions.values():
        for ev_name, _ in reg_data["events"]:
            item_set.add(ev_name)
    for b_item in c.base.values():
        if b_item:
            item_set.add(b_item)
    for v_members in logic.virtual.values():
        for mem in v_members:
            if mem.startswith("Souls|"):
                for s_it in mem.split("|")[1:]:
                    item_set.add(s_it)

    # Also scan ASTs of all active rules just in case an unreferenced constant item exists
    def _collect_rule_items(fn: Any) -> None:
        src = rev_rules.get(fn)
        if not src:
            raise KeyError("Rule function missing from rules._RULE_FUNCTIONS")
        tree = ast.parse(src, mode="eval")
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "c"
                and node.func.attr == "get"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                item_set.add(node.args[0].value)

    for reg_data in logic.regions.values():
        for _, fn in reg_data["exits"]:
            _collect_rule_items(fn)
        for _, fn in reg_data["locations"]:
            _collect_rule_items(fn)
        for _, fn in reg_data["events"]:
            _collect_rule_items(fn)
    for fn in logic.virtual_rules.values():
        _collect_rule_items(fn)
    for pairs in logic.location_rules.values():
        for _, fn in pairs:
            _collect_rule_items(fn)

    item_names = sorted(item_set)
    item_id_of = {name: idx for idx, name in enumerate(item_names)}

    region_names = sorted(logic.regions.keys())
    region_id_of = {name: idx for idx, name in enumerate(region_names)}
    root_region_id = region_id_of["Root"]

    # 2. RPN compiler with memoization across rule functions and sub-lambdas
    prog_offsets: list[int] = []
    prog_lengths: list[int] = []
    rpn_stream: list[int] = []
    prog_cache: dict[str, int] = {}

    stones_tuple = tuple(STONES)
    medallions_tuple = tuple(MEDALLIONS)
    rewards_tuple = tuple(STONES + MEDALLIONS)

    def _compile_expr_node(node: ast.AST, out: list[int]) -> None:
        if isinstance(node, ast.Constant):
            if node.value is True:
                out.append(pack_inst(OP_CONST_TRUE))
                return
            if node.value is False:
                out.append(pack_inst(OP_CONST_FALSE))
                return
            raise ValueError(f"Unexpected constant in rule AST: {node.value!r}")

        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            _compile_expr_node(node.operand, out)
            out.append(pack_inst(OP_NOT))
            return

        if isinstance(node, ast.BoolOp):
            is_and = isinstance(node.op, ast.And)
            jmp_op = OP_JZ_KEEP if is_and else OP_JNZ_KEEP
            patch_sites: list[int] = []
            _compile_expr_node(node.values[0], out)
            for sub in node.values[1:]:
                j_idx = len(out)
                out.append(0)  # placeholder for short-circuit jump
                patch_sites.append(j_idx)
                _compile_expr_node(sub, out)
            end_idx = len(out)
            for j_idx in patch_sites:
                # pc in interpreter increments by 1 after reading instruction, so jump delta is (end_idx - j_idx - 1)
                out[j_idx] = pack_jump(jmp_op, end_idx - j_idx - 1)
            return

        if isinstance(node, ast.Subscript):
            # s.tod[a]
            out.append(pack_inst(OP_TOD))
            return

        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr == "has_bottle":
                out.append(pack_inst(OP_HAS_BOTTLE))
                return
            if attr == "at":
                reg_name = node.args[0].value
                sub_lambda = node.args[1]
                sub_src = ast.unparse(sub_lambda)
                sub_prog_id = _compile_lambda_source(sub_src, sub_lambda.body)
                out.append(pack_inst(OP_AT_REGION, region_id_of[reg_name], sub_prog_id))
                return
            raise ValueError(f"Unsupported call attribute in rule AST: {attr}")

        if isinstance(node, ast.Compare) and len(node.ops) == 1 and len(node.comparators) == 1:
            op = node.ops[0]
            left = node.left
            right = node.comparators[0]
            if isinstance(op, ast.Eq) and isinstance(left, ast.Name) and left.id == "a" and isinstance(right, ast.Constant):
                age_idx = 0 if right.value == "child" else 1
                out.append(pack_inst(OP_IS_AGE, age_idx, 0))
                return
            if isinstance(op, ast.GtE) and isinstance(right, ast.Constant) and isinstance(right.value, int):
                thresh = int(right.value)
                if thresh <= 0:
                    out.append(pack_inst(OP_CONST_TRUE))
                    return
                if isinstance(left, ast.Call) and isinstance(left.func, ast.Attribute):
                    owner = left.func.value.id if isinstance(left.func.value, ast.Name) else ""
                    attr = left.func.attr
                    if owner == "c" and attr == "get":
                        it_name = left.args[0].value
                        out.append(pack_inst(OP_ITEM_GTE, item_id_of[it_name], thresh))
                        return
                    if owner == "s" and attr == "hearts":
                        out.append(pack_inst(OP_HEARTS_GTE, 0, thresh))
                        return
                    if owner == "s" and attr == "reward_count":
                        tup = ast.literal_eval(left.args[0])
                        if tup == stones_tuple:
                            out.append(pack_inst(OP_STONES_GTE, 0, thresh))
                            return
                        if tup == medallions_tuple:
                            out.append(pack_inst(OP_MEDALLIONS_GTE, 0, thresh))
                            return
                        if tup == rewards_tuple:
                            out.append(pack_inst(OP_REWARDS_GTE, 0, thresh))
                            return
            raise ValueError(f"Unsupported Compare in rule AST: {ast.unparse(node)}")

        raise ValueError(f"Unsupported AST node in compiled rule: {ast.dump(node)}")

    def _compile_lambda_source(src_key: str, body_node: ast.AST | None = None) -> int:
        cached = prog_cache.get(src_key)
        if cached is not None:
            return cached
        if body_node is None:
            lam = ast.parse(src_key, mode="eval").body
            assert isinstance(lam, ast.Lambda)
            body_node = lam.body
        body_node = _fold_bool_ast(body_node)
        buf: list[int] = []
        _compile_expr_node(body_node, buf)
        prog_id = len(prog_offsets)
        prog_offsets.append(len(rpn_stream))
        prog_lengths.append(len(buf))
        rpn_stream.extend(buf)
        prog_cache[src_key] = prog_id
        return prog_id

    def _compile_fn(fn: Any) -> int:
        src = rev_rules[fn]
        return _compile_lambda_source(src)

    # 3. Build placement universe (exact keys of ``placements`` in ``c.sweep``)
    placements_template: dict[str, str | None] = dict(c.base)
    for gid in c.logic_locations:
        placements_template.setdefault(vname(gid), None)

    place_names = sorted(placements_template.keys())
    place_id_of = {name: idx for idx, name in enumerate(place_names)}
    logic_loc_gids = list(c.logic_locations)
    logic_loc_set_vnames = {vname(g) for g in logic_loc_gids}

    base_place_items = [NONE_ITEM] * len(place_names)
    for p_name, it_name in placements_template.items():
        if p_name in logic_loc_set_vnames:
            base_place_items[place_id_of[p_name]] = NONE_ITEM
        elif it_name is not None:
            base_place_items[place_id_of[p_name]] = item_id_of[it_name]

    logic_loc_place_ids = [place_id_of[vname(g)] for g in logic_loc_gids]

    # 4. Region exits, events, and region-bound AP locations in ``placements``
    time_region_flags = [1 if r in logic.time_regions else 0 for r in region_names]
    exit_offsets = [0]
    exit_targets: list[int] = []
    exit_progs: list[int] = []

    event_offsets = [0]
    event_items: list[int] = []
    event_progs: list[int] = []

    reg_loc_offsets = [0]
    reg_loc_place_ids: list[int] = []
    reg_loc_progs: list[int] = []

    for r_name in region_names:
        r_data = logic.regions[r_name]
        for target_name, fn in r_data["exits"]:
            exit_targets.append(region_id_of[target_name])
            exit_progs.append(_compile_fn(fn))
        exit_offsets.append(len(exit_targets))

        for ev_name, fn in r_data["events"]:
            event_items.append(item_id_of[ev_name])
            event_progs.append(_compile_fn(fn))
        event_offsets.append(len(event_items))

        for loc_name, fn in r_data["locations"]:
            if loc_name in place_id_of:
                reg_loc_place_ids.append(place_id_of[loc_name])
                reg_loc_progs.append(_compile_fn(fn))
        reg_loc_offsets.append(len(reg_loc_place_ids))

    # 5. Virtual members & virtual locations
    vmem_index_of: dict[str, int] = {}
    vmem_kinds: list[int] = []
    vmem_arg0: list[int] = []
    vmem_arg1: list[int] = []
    vmem_arg2: list[int] = []
    soul_req_pool: list[int] = []
    aploc_rule_regs: list[int] = []
    aploc_rule_progs: list[int] = []

    def _intern_vmem(member: str) -> int:
        existing = vmem_index_of.get(member)
        if existing is not None:
            return existing
        idx = len(vmem_kinds)
        vmem_index_of[member] = idx
        if member in logic.virtual_rules:
            vmem_kinds.append(VMEM_VRULE)
            vmem_arg0.append(_compile_fn(logic.virtual_rules[member]))
            vmem_arg1.append(0)
            vmem_arg2.append(0)
            return idx
        if member.startswith("Souls|"):
            items = [item_id_of[x] for x in member.split("|")[1:]]
            start = len(soul_req_pool)
            soul_req_pool.extend(items)
            vmem_kinds.append(VMEM_SOULS)
            vmem_arg0.append(start)
            vmem_arg1.append(len(items))
            vmem_arg2.append(0)
            return idx
        only, stripped = split_age_member(member)
        age_code = 0 if only == "child" else (1 if only == "adult" else 2)
        if stripped.startswith(REGION_MEMBER):
            reg_name = stripped[len(REGION_MEMBER):]
            vmem_kinds.append(VMEM_REGION)
            vmem_arg0.append(region_id_of[reg_name])
            vmem_arg1.append(age_code)
            vmem_arg2.append(0)
            return idx
        pairs = logic.location_rules.get(stripped, ())
        start = len(aploc_rule_regs)
        for r_name, fn in pairs:
            aploc_rule_regs.append(region_id_of[r_name])
            aploc_rule_progs.append(_compile_fn(fn))
        vmem_kinds.append(VMEM_APLOC)
        vmem_arg0.append(start)
        vmem_arg1.append(len(pairs))
        vmem_arg2.append(age_code)
        return idx

    virt_place_ids: list[int] = []
    virt_mem_offsets = [0]
    virt_mem_indices: list[int] = []
    for v_name in sorted(logic.virtual.keys()):
        if v_name not in place_id_of:
            continue
        virt_place_ids.append(place_id_of[v_name])
        for mem in logic.virtual[v_name]:
            virt_mem_indices.append(_intern_vmem(mem))
        virt_mem_offsets.append(len(virt_mem_indices))

    vrule_place_ids: list[int] = []
    vrule_progs: list[int] = []
    for vr_name in sorted(logic.virtual_rules.keys()):
        if vr_name not in place_id_of:
            continue
        vrule_place_ids.append(place_id_of[vr_name])
        vrule_progs.append(_compile_fn(logic.virtual_rules[vr_name]))

    # 6. Bundles, starting counts, goals, and assumed-fill bitmasks
    bundles = [
        (item_id_of[src_it], item_id_of[dst_it], int(cnt))
        for src_it, (dst_it, cnt) in sorted(logic.bundles.items())
    ]
    starting_counts = [0] * len(item_names)
    for it_name, cnt in c.starting.items():
        if cnt > 0:
            starting_counts[item_id_of[it_name]] = int(cnt)

    check_child_door = bool(not c.settings["open_door_of_time"] and c.settings["starting_age"] == "child")
    door_stones_map = {
        "song": (),
        "vanilla": ("Goron Ruby", "Zora Sapphire"),
        "all": ("Kokiri Emerald", "Goron Ruby", "Zora Sapphire"),
    }
    door_goal_names = (
        ("Ocarina", "Song of Time") + door_stones_map[c.settings["door_of_time_requirement"]]
        if check_child_door
        else ()
    )
    door_goal_ids = [item_id_of[x] for x in door_goal_names]

    num_ll = len(logic_loc_gids)
    ll_index_of = {g: idx for idx, g in enumerate(logic_loc_gids)}
    mask_words = max(1, (num_ll + 31) // 32)

    def _pack_ll_mask(gid_iterable: Any) -> list[int]:
        words = [0] * mask_words
        for g in gid_iterable:
            idx = ll_index_of.get(g)
            if idx is not None:
                words[idx >> 5] |= 1 << (idx & 31)
        return words

    castle_junk_set = set(c.castle_junk)
    castle_junk_indices = [ll_index_of[g] for g in c.castle_junk if g in ll_index_of]
    trap_locs = {
        g
        for g in c.shuffled
        if g not in castle_junk_set and c.shuffled[g]["form"] in ("chest", "world") and c.shuffled[g]["source"] != "song"
    }
    trap_loc_mask = _pack_ll_mask(trap_locs)

    total_traps = sum(
        1
        for i in (Counter(c.pool) - Counter(c._synthetic_pool_items)).elements()
        if i not in c.relevant and is_trap_item(i)
    )

    elig_sets = c._pruned_elig or {
        item: frozenset(g for g in logic_loc_gids if c.allowed(item, g))
        for item in set(c.progression)
    }
    witness_sets = c._witness_elig or elig_sets

    unique_prog_names = sorted(set(c.progression))
    unique_prog_items = [item_id_of[name] for name in unique_prog_names]
    u_idx_of = {name: idx for idx, name in enumerate(unique_prog_names)}

    unique_prog_elig_masks: list[int] = []
    unique_prog_witness_masks: list[int] = []
    unique_prog_restricted: list[int] = []
    unique_prog_elig_len: list[int] = []
    unique_prog_witness_len: list[int] = []
    for name in unique_prog_names:
        unique_prog_elig_masks.extend(_pack_ll_mask(elig_sets[name]))
        unique_prog_witness_masks.extend(_pack_ll_mask(witness_sets[name]))
        unique_prog_restricted.append(1 if name in c.restricted_dungeon else 0)
        unique_prog_elig_len.append(len(elig_sets[name]))
        unique_prog_witness_len.append(len(witness_sets[name]))

    prog_items = [u_idx_of[name] for name in c.progression]

    # Non-progression dungeon-restricted items (maps/compasses)
    syn_counter = Counter(c._synthetic_pool_items)
    rest_counter = Counter(i for i in c.pool if i not in c.relevant) - syn_counter
    rest_counter[CASTLE_JUNK] -= len(c.castle_junk)
    non_prog_rd_items: list[int] = []
    non_prog_rd_elig_masks: list[int] = []
    non_prog_rd_nonlogic_cap: list[int] = []
    for item_name, cnt in sorted((+rest_counter).items()):
        if item_name not in c.restricted_dungeon:
            continue
        non_logic_free = sum(
            1
            for g in c.shuffled
            if g not in castle_junk_set and vname(g) not in logic.virtual and c.allowed(item_name, g)
        )
        ll_mask = _pack_ll_mask(g for g in logic_loc_gids if c.allowed(item_name, g))
        rem_nonlogic = non_logic_free
        for _ in range(cnt):
            if rem_nonlogic > 0:
                rem_nonlogic -= 1
            else:
                non_prog_rd_items.append(item_id_of[item_name])
                non_prog_rd_elig_masks.extend(ll_mask)
                non_prog_rd_nonlogic_cap.append(0)

    return CompiledArchetype(
        archetype_id=archetype_id,
        seed_key_template=seed_key_template,
        options=dict(c.options),
        open_forest=bool(c.settings["open_forest"] == "closed_deku"),
        subtag=subtag,
        item_names=item_names,
        region_names=region_names,
        place_names=place_names,
        logic_loc_gids=logic_loc_gids,
        root_region_id=root_region_id,
        triforce_id=item_id_of["Triforce"],
        time_travel_id=item_id_of["Time Travel"],
        heart_container_id=item_id_of["Heart Container"],
        poh_id=item_id_of["Piece of Heart"],
        poh_tcg_id=item_id_of["Piece of Heart (Treasure Chest Game)"],
        bottle_ids=[item_id_of[b] for b in logic.bottles],
        stone_ids=[item_id_of[s] for s in STONES],
        medallion_ids=[item_id_of[m] for m in MEDALLIONS],
        soul_ids=[item_id_of[s] for s in c.souls["items"]],
        door_goal_ids=door_goal_ids,
        check_child_door=check_child_door,
        full_accessibility=(c.options["accessibility"] == "full"),
        bundles=bundles,
        starting_counts=starting_counts,
        time_region_flags=time_region_flags,
        exit_offsets=exit_offsets,
        exit_targets=exit_targets,
        exit_progs=exit_progs,
        event_offsets=event_offsets,
        event_items=event_items,
        event_progs=event_progs,
        reg_loc_offsets=reg_loc_offsets,
        reg_loc_place_ids=reg_loc_place_ids,
        reg_loc_progs=reg_loc_progs,
        vmem_kinds=vmem_kinds,
        vmem_arg0=vmem_arg0,
        vmem_arg1=vmem_arg1,
        vmem_arg2=vmem_arg2,
        soul_req_pool=soul_req_pool,
        aploc_rule_regs=aploc_rule_regs,
        aploc_rule_progs=aploc_rule_progs,
        virt_place_ids=virt_place_ids,
        virt_mem_offsets=virt_mem_offsets,
        virt_mem_indices=virt_mem_indices,
        vrule_place_ids=vrule_place_ids,
        vrule_progs=vrule_progs,
        base_place_items=base_place_items,
        logic_loc_place_ids=logic_loc_place_ids,
        mask_words=mask_words,
        trap_loc_mask=trap_loc_mask,
        castle_junk_indices=castle_junk_indices,
        castle_junk_item_id=item_id_of[CASTLE_JUNK],
        total_traps=total_traps,
        non_prog_rd_items=non_prog_rd_items,
        non_prog_rd_elig_masks=non_prog_rd_elig_masks,
        non_prog_rd_nonlogic_cap=non_prog_rd_nonlogic_cap,
        prog_items=prog_items,
        unique_prog_items=unique_prog_items,
        unique_prog_elig_masks=unique_prog_elig_masks,
        unique_prog_witness_masks=unique_prog_witness_masks,
        unique_prog_restricted=unique_prog_restricted,
        unique_prog_elig_len=unique_prog_elig_len,
        unique_prog_witness_len=unique_prog_witness_len,
        prog_offsets=prog_offsets,
        prog_lengths=prog_lengths,
        rpn_stream=rpn_stream,
    )


def eval_rpn_python(
    arch: CompiledArchetype,
    prog_id: int,
    inv: list[int],
    reached_child: list[bool],
    reached_adult: list[bool],
    tod_child: bool,
    tod_adult: bool,
    age: int,
) -> bool:
    """Reference Python evaluator for RPN bytecode (mirrors the CUDA device interpreter)."""
    start = arch.prog_offsets[prog_id]
    end = start + arch.prog_lengths[prog_id]
    stack: list[bool] = []
    pc = start
    while pc < end:
        inst = arch.rpn_stream[pc]
        pc += 1
        op = inst & 0xFF
        arg_a = (inst >> 8) & 0xFFF
        arg_b = (inst >> 20) & 0xFFF
        if op == OP_JZ_KEEP:
            if not stack[-1]:
                pc += (inst >> 8) & 0xFFFFFF
            else:
                stack.pop()
        elif op == OP_JNZ_KEEP:
            if stack[-1]:
                pc += (inst >> 8) & 0xFFFFFF
            else:
                stack.pop()
        elif op == OP_CONST_FALSE:
            stack.append(False)
        elif op == OP_CONST_TRUE:
            stack.append(True)
        elif op == OP_NOT:
            stack[-1] = not stack[-1]
        elif op == OP_AND:
            b = stack.pop()
            stack[-1] = stack[-1] and b
        elif op == OP_OR:
            b = stack.pop()
            stack[-1] = stack[-1] or b
        elif op == OP_ITEM_GTE:
            stack.append(inv[arg_a] >= arg_b)
        elif op == OP_IS_AGE:
            stack.append(age == arg_a)
        elif op == OP_TOD:
            stack.append(tod_child if age == 0 else tod_adult)
        elif op == OP_HAS_BOTTLE:
            stack.append(any(inv[b] > 0 for b in arch.bottle_ids))
        elif op == OP_HEARTS_GTE:
            hearts = 3 + inv[arch.heart_container_id] + (inv[arch.poh_id] + inv[arch.poh_tcg_id]) // 4
            stack.append(hearts >= arg_b)
        elif op == OP_STONES_GTE:
            cnt = sum(1 for s in arch.stone_ids if inv[s] > 0)
            stack.append(cnt >= arg_b)
        elif op == OP_MEDALLIONS_GTE:
            cnt = sum(1 for m in arch.medallion_ids if inv[m] > 0)
            stack.append(cnt >= arg_b)
        elif op == OP_REWARDS_GTE:
            cnt = sum(1 for s in arch.stone_ids if inv[s] > 0) + sum(1 for m in arch.medallion_ids if inv[m] > 0)
            stack.append(cnt >= arg_b)
        elif op == OP_AT_REGION:
            ok = (
                reached_child[arg_a]
                and eval_rpn_python(arch, arg_b, inv, reached_child, reached_adult, tod_child, tod_adult, 0)
            ) or (
                reached_adult[arg_a]
                and eval_rpn_python(arch, arg_b, inv, reached_child, reached_adult, tod_child, tod_adult, 1)
            )
            stack.append(ok)
        else:
            raise RuntimeError(f"Unknown RPN opcode: {op}")
    return bool(stack[-1]) if stack else False


def sweep_rpn_python(
    arch: CompiledArchetype,
    placed_gid_to_item: dict[str, str],
    before_adult: bool = False,
) -> tuple[set[str], int, bool]:
    """Run full reachability sweep using compiled RPN tables; returns ``(collected_names, spheres, has_triforce)``."""
    item_id_of = {n: i for i, n in enumerate(arch.item_names)}
    bundle_map = {src: (dst, cnt) for src, dst, cnt in arch.bundles}

    place_items = list(arch.base_place_items)
    for ll_idx, gid in enumerate(arch.logic_loc_gids):
        it_name = placed_gid_to_item.get(gid)
        if it_name is not None and it_name in item_id_of:
            place_items[arch.logic_loc_place_ids[ll_idx]] = item_id_of[it_name]

    inv = list(arch.starting_counts)
    if before_adult:
        inv[arch.time_travel_id] = 0
        place_items = [NONE_ITEM if x == arch.time_travel_id else x for x in place_items]

    for src_id, dst_id, mult in arch.bundles:
        if inv[src_id] > 0:
            inv[dst_id] += mult * inv[src_id]

    num_regs = len(arch.region_names)
    r_child = [False] * num_regs
    r_adult = [False] * num_regs
    tod_c = False
    tod_a = False
    collected = [False] * len(arch.place_names)
    spheres = 0

    while True:
        # Expand regions & events to fixed point
        if not any(r_child) and not any(r_adult):
            r_child[arch.root_region_id] = True
            r_adult[arch.root_region_id] = True
        changed = True
        while changed:
            changed = False
            for age_idx, reached in ((0, r_child), (1, r_adult)):
                frontier = [ri for ri, flag in enumerate(reached) if flag]
                while frontier:
                    reg = frontier.pop()
                    if arch.time_region_flags[reg]:
                        if age_idx == 0:
                            tod_c = True
                        else:
                            tod_a = True
                    for ei in range(arch.exit_offsets[reg], arch.exit_offsets[reg + 1]):
                        tgt = arch.exit_targets[ei]
                        if not reached[tgt] and eval_rpn_python(
                            arch, arch.exit_progs[ei], inv, r_child, r_adult, tod_c, tod_a, age_idx
                        ):
                            reached[tgt] = True
                            frontier.append(tgt)
                            changed = True
            for age_idx, reached in ((0, r_child), (1, r_adult)):
                for reg, flag in enumerate(reached):
                    if not flag:
                        continue
                    for evi in range(arch.event_offsets[reg], arch.event_offsets[reg + 1]):
                        ev_it = arch.event_items[evi]
                        if inv[ev_it] < 1 and eval_rpn_python(
                            arch, arch.event_progs[evi], inv, r_child, r_adult, tod_c, tod_a, age_idx
                        ):
                            inv[ev_it] = 1
                            changed = True
            if changed:
                continue
            for age_idx, reached in ((0, r_child), (1, r_adult)):
                for reg, flag in enumerate(reached):
                    if not flag:
                        continue
                    for ei in range(arch.exit_offsets[reg], arch.exit_offsets[reg + 1]):
                        tgt = arch.exit_targets[ei]
                        if not reached[tgt] and eval_rpn_python(
                            arch, arch.exit_progs[ei], inv, r_child, r_adult, tod_c, tod_a, age_idx
                        ):
                            reached[tgt] = True
                            changed = True

        new_places: set[int] = set()
        for reg in range(num_regs):
            if not (r_child[reg] or r_adult[reg]):
                continue
            for li in range(arch.reg_loc_offsets[reg], arch.reg_loc_offsets[reg + 1]):
                pid = arch.reg_loc_place_ids[li]
                if collected[pid]:
                    continue
                prog = arch.reg_loc_progs[li]
                if (r_child[reg] and eval_rpn_python(arch, prog, inv, r_child, r_adult, tod_c, tod_a, 0)) or (
                    r_adult[reg] and eval_rpn_python(arch, prog, inv, r_child, r_adult, tod_c, tod_a, 1)
                ):
                    new_places.add(pid)

        vmem_cache: dict[int, bool] = {}

        def _vmem_ok(vm_idx: int) -> bool:
            cached = vmem_cache.get(vm_idx)
            if cached is not None:
                return cached
            kind = arch.vmem_kinds[vm_idx]
            a0 = arch.vmem_arg0[vm_idx]
            a1 = arch.vmem_arg1[vm_idx]
            a2 = arch.vmem_arg2[vm_idx]
            res = False
            if kind == VMEM_VRULE:
                res = eval_rpn_python(arch, a0, inv, r_child, r_adult, tod_c, tod_a, 0)
            elif kind == VMEM_SOULS:
                res = all(inv[arch.soul_req_pool[k]] >= 1 for k in range(a0, a0 + a1))
            elif kind == VMEM_REGION:
                if a1 == 0:
                    res = r_child[a0]
                elif a1 == 1:
                    res = r_adult[a0]
                else:
                    res = r_child[a0] or r_adult[a0]
            elif kind == VMEM_APLOC:
                ages = (0,) if a2 == 0 else ((1,) if a2 == 1 else (0, 1))
                for k in range(a0, a0 + a1):
                    reg = arch.aploc_rule_regs[k]
                    prog = arch.aploc_rule_progs[k]
                    for ag in ages:
                        if (r_child[reg] if ag == 0 else r_adult[reg]) and eval_rpn_python(
                            arch, prog, inv, r_child, r_adult, tod_c, tod_a, ag
                        ):
                            res = True
                            break
                    if res:
                        break
            vmem_cache[vm_idx] = res
            return res

        for vi, pid in enumerate(arch.virt_place_ids):
            if collected[pid]:
                continue
            m0 = arch.virt_mem_offsets[vi]
            m1 = arch.virt_mem_offsets[vi + 1]
            if all(_vmem_ok(arch.virt_mem_indices[m]) for m in range(m0, m1)):
                new_places.add(pid)

        for vri, pid in enumerate(arch.vrule_place_ids):
            if collected[pid]:
                continue
            if eval_rpn_python(arch, arch.vrule_progs[vri], inv, r_child, r_adult, tod_c, tod_a, 0):
                new_places.add(pid)

        if not new_places:
            break
        spheres += 1
        for pid in sorted(new_places):
            collected[pid] = True
            it_id = place_items[pid]
            if it_id != NONE_ITEM:
                inv[it_id] += 1
                bnd = bundle_map.get(it_id)
                if bnd is not None:
                    inv[bnd[0]] += bnd[1]

    collected_names = {arch.place_names[pid] for pid, flag in enumerate(collected) if flag}
    return collected_names, spheres, inv[arch.triforce_id] > 0
