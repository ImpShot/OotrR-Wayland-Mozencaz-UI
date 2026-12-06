// Native NVIDIA CUDA (sm_120 Blackwell) Cooperative Shared-Memory Block-Per-Seed Solver
// for OoT Remake Universal Chaos Seed Studio.
//
// Architecture:
//   1 CUDA Thread Block (128 threads) = 1 Seed in flight.
//   All per-seed state (~24 KB) lives 100% inside on-chip Shared Memory (SRAM),
//   eliminating global-memory scratch traffic and cross-seed warp divergence while
//   parallelizing region expansion, RPN virtual-member evaluation, virtual location
//   sweeps, and candidate slot filtering 128-way across the block!

#include <cuda_runtime.h>
#include <stdint.h>
#include <string.h>

#define BLOCK_THREADS    128
#define MAX_ITEMS        1024
#define MAX_REGIONS      768
#define REG_WORDS        24
#define MAX_PLACES       4096
#define PLACE_WORDS      128
#define MAX_VMEMS        3072
#define MAX_LOGIC_LOCS   2048
#define LL_WORDS         64
#define MAX_UNIQUE_PROG  512
#define TODO_CAP         1024
#define RPN_STACK_CAP    64
#define NONE_ITEM        0xFFFFu

#define OP_CONST_FALSE    0u
#define OP_CONST_TRUE     1u
#define OP_NOT            2u
#define OP_AND            3u
#define OP_OR             4u
#define OP_ITEM_GTE       5u
#define OP_IS_AGE         6u
#define OP_TOD            7u
#define OP_HAS_BOTTLE     8u
#define OP_HEARTS_GTE     9u
#define OP_STONES_GTE     10u
#define OP_MEDALLIONS_GTE 11u
#define OP_REWARDS_GTE    12u
#define OP_AT_REGION      13u
#define OP_JZ_KEEP        14u
#define OP_JNZ_KEEP       15u

#define VMEM_VRULE  0
#define VMEM_SOULS  1
#define VMEM_REGION 2
#define VMEM_APLOC  3

struct ArchHeader {
    uint32_t num_items;
    uint32_t num_regions;
    uint32_t num_places;
    uint32_t num_logic_locs;
    uint32_t mask_words;
    uint32_t root_region_id;
    uint32_t triforce_id;
    uint32_t time_travel_id;
    uint32_t heart_container_id;
    uint32_t poh_id;
    uint32_t poh_tcg_id;
    uint32_t castle_junk_item_id;
    uint32_t check_child_door;
    uint32_t full_accessibility;
    uint32_t total_traps;

    uint32_t num_bottles;
    uint32_t num_stones;
    uint32_t num_medallions;
    uint32_t num_souls;
    uint32_t num_door_goals;
    uint32_t num_bundles;
    uint32_t num_vmems;
    uint32_t num_virts;
    uint32_t num_vrules;
    uint32_t num_castle_junk;
    uint32_t num_non_prog_rd;
    uint32_t num_prog_items;
    uint32_t num_unique_prog;
    uint32_t num_progs;
    uint32_t rpn_len;
};

struct ArchPointers {
    const uint32_t* bottle_ids;
    const uint32_t* stone_ids;
    const uint32_t* medallion_ids;
    const uint32_t* soul_ids;
    const uint32_t* door_goal_ids;
    const uint32_t* bundle_triples;
    const uint16_t* starting_counts;
    const uint8_t*  time_region_flags;

    const uint32_t* exit_offsets;
    const uint32_t* exit_targets;
    const uint32_t* exit_progs;

    const uint32_t* event_offsets;
    const uint32_t* event_items;
    const uint32_t* event_progs;

    const uint32_t* reg_loc_offsets;
    const uint32_t* reg_loc_place_ids;
    const uint32_t* reg_loc_progs;

    const uint8_t*  vmem_kinds;
    const uint32_t* vmem_arg0;
    const uint32_t* vmem_arg1;
    const uint32_t* vmem_arg2;
    const uint32_t* soul_req_pool;
    const uint32_t* aploc_rule_regs;
    const uint32_t* aploc_rule_progs;

    const uint32_t* virt_place_ids;
    const uint32_t* virt_mem_offsets;
    const uint32_t* virt_mem_indices;

    const uint32_t* vrule_place_ids;
    const uint32_t* vrule_progs;

    const uint16_t* base_place_items;
    const uint32_t* logic_loc_place_ids;
    const uint32_t* trap_loc_mask;
    const uint32_t* castle_junk_indices;

    const uint32_t* non_prog_rd_items;
    const uint32_t* non_prog_rd_elig_masks;

    const uint16_t* prog_items;
    const uint32_t* unique_prog_items;
    const uint32_t* unique_prog_elig_masks;
    const uint32_t* unique_prog_witness_masks;
    const uint8_t*  unique_prog_restricted;
    const uint32_t* unique_prog_elig_len;
    const uint32_t* unique_prog_witness_len;

    const uint32_t* prog_offsets;
    const uint32_t* prog_lengths;
    const uint32_t* rpn_stream;
};

// ~26.8 KB on-chip SRAM per block (allows 3-4 concurrent blocks per SM on RTX 5080!)
struct SharedSeedState {
    uint16_t inv[MAX_ITEMS];
    uint16_t ll_placed[MAX_LOGIC_LOCS];
    uint16_t cand_buf[MAX_LOGIC_LOCS];
    uint8_t  ll_sphere[MAX_LOGIC_LOCS];
    uint8_t  vmem_val[MAX_VMEMS];
    uint16_t todo_ring[TODO_CAP];
    uint16_t order_buf[TODO_CAP];
    int32_t  sort_key[TODO_CAP];
    uint16_t remaining_u[MAX_UNIQUE_PROG];

    uint32_t r_child[REG_WORDS];
    uint32_t r_adult[REG_WORDS];
    uint32_t base_collected[PLACE_WORDS];
    uint32_t col_bits[PLACE_WORDS];
    uint32_t col2_bits[PLACE_WORDS];
    uint32_t new_bits[PLACE_WORDS];

    uint32_t tod_c;
    uint32_t tod_a;
    uint32_t step_changed;
    uint32_t any_new;
    uint32_t n_cands;
    uint16_t spheres_out;
};

struct SphereTuneParams {
    uint32_t enabled;          // 0 = exact baseline behavior, 1 = apply sphere tuning
    uint32_t deep_bias_pct;    // 0..100 probability of applying sphere routing preference
    uint32_t routing_mode;     // 0 = standard (!base_collected), 1 = flat_open (min sphere), 2 = frontier_deep (max sphere)
    uint32_t witness_mode;     // 0 = alternating, 1 = +1 bottleneck_first, 2 = -1 broad_first, 3 = random_flat
    uint32_t sphere0_prog_cap; // 0 = disabled; >0 = max progression items allowed in Sphere-0 base_collected
    uint32_t best_of_k;        // 1..4 candidate valid fills evaluated per seed
    uint32_t target_spheres;   // 0 = disabled; >0 = keep valid fill minimizing |spheres - target_spheres|
};

struct SeedGpuResult {
    uint8_t  ok;
    uint8_t  fail_code;
    uint16_t attempts;
    uint16_t swaps;
    uint16_t spheres;
    uint16_t unreachable_count;
    uint16_t bottleneck_u_idx;
    uint16_t first_missing_ll;
    uint16_t pad;
};

__device__ __forceinline__ uint64_t splitmix64(uint64_t& state) {
    uint64_t z = (state += 0x9E3779B97F4A7C15ULL);
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
    z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
    return z ^ (z >> 31);
}

__device__ __forceinline__ uint32_t rng_below(uint64_t& state, uint32_t n) {
    if (n <= 1u) return 0u;
    return (uint32_t)(splitmix64(state) % (uint64_t)n);
}

__device__ __forceinline__ bool bit_get(const uint32_t* words, uint32_t idx) {
    return ((words[idx >> 5] >> (idx & 31u)) & 1u) != 0u;
}

__device__ __forceinline__ void bit_set_atomic(uint32_t* words, uint32_t idx) {
    atomicOr(&words[idx >> 5], (1u << (idx & 31u)));
}

__device__ bool eval_rpn_leaf(
    const ArchHeader& h,
    const ArchPointers& p,
    uint32_t prog_id,
    const uint16_t* inv,
    bool tod_c,
    bool tod_a,
    uint32_t age
) {
    uint32_t pc = p.prog_offsets[prog_id];
    uint32_t end = pc + p.prog_lengths[prog_id];
    uint8_t stack[RPN_STACK_CAP];
    int sp = 0;
    for (; pc < end; ++pc) {
        uint32_t inst = p.rpn_stream[pc];
        uint32_t op = inst & 0xFFu;
        uint32_t a = (inst >> 8) & 0xFFFu;
        uint32_t b = (inst >> 20) & 0xFFFu;
        switch (op) {
            case OP_JZ_KEEP:
                if (!stack[sp - 1]) { pc += (inst >> 8); } else { --sp; }
                break;
            case OP_JNZ_KEEP:
                if (stack[sp - 1]) { pc += (inst >> 8); } else { --sp; }
                break;
            case OP_CONST_FALSE: stack[sp++] = 0; break;
            case OP_CONST_TRUE:  stack[sp++] = 1; break;
            case OP_NOT:         stack[sp - 1] = !stack[sp - 1]; break;
            case OP_AND:         { uint8_t rhs = stack[--sp]; stack[sp - 1] = (stack[sp - 1] && rhs); break; }
            case OP_OR:          { uint8_t rhs = stack[--sp]; stack[sp - 1] = (stack[sp - 1] || rhs); break; }
            case OP_ITEM_GTE:    stack[sp++] = (inv[a] >= b) ? 1 : 0; break;
            case OP_IS_AGE:      stack[sp++] = (age == a) ? 1 : 0; break;
            case OP_TOD:         stack[sp++] = ((age == 0u) ? tod_c : tod_a) ? 1 : 0; break;
            case OP_HAS_BOTTLE: {
                uint8_t any_b = 0;
                for (uint32_t i = 0; i < h.num_bottles; ++i) {
                    if (inv[p.bottle_ids[i]] > 0) { any_b = 1; break; }
                }
                stack[sp++] = any_b;
                break;
            }
            case OP_HEARTS_GTE: {
                uint32_t pieces = (uint32_t)inv[h.poh_id] + (uint32_t)inv[h.poh_tcg_id];
                uint32_t hearts = 3u + (uint32_t)inv[h.heart_container_id] + (pieces >> 2);
                stack[sp++] = (hearts >= b) ? 1 : 0;
                break;
            }
            case OP_STONES_GTE: {
                uint32_t c = 0;
                for (uint32_t i = 0; i < h.num_stones; ++i) if (inv[p.stone_ids[i]] > 0) ++c;
                stack[sp++] = (c >= b) ? 1 : 0;
                break;
            }
            case OP_MEDALLIONS_GTE: {
                uint32_t c = 0;
                for (uint32_t i = 0; i < h.num_medallions; ++i) if (inv[p.medallion_ids[i]] > 0) ++c;
                stack[sp++] = (c >= b) ? 1 : 0;
                break;
            }
            case OP_REWARDS_GTE: {
                uint32_t c = 0;
                for (uint32_t i = 0; i < h.num_stones; ++i) if (inv[p.stone_ids[i]] > 0) ++c;
                for (uint32_t i = 0; i < h.num_medallions; ++i) if (inv[p.medallion_ids[i]] > 0) ++c;
                stack[sp++] = (c >= b) ? 1 : 0;
                break;
            }
            default:
                stack[sp++] = 0;
                break;
        }
    }
    return sp > 0 && stack[sp - 1] != 0;
}

__device__ bool eval_rpn(
    const ArchHeader& h,
    const ArchPointers& p,
    uint32_t prog_id,
    const uint16_t* inv,
    const uint32_t* r_child,
    const uint32_t* r_adult,
    bool tod_c,
    bool tod_a,
    uint32_t age
) {
    uint32_t pc = p.prog_offsets[prog_id];
    uint32_t end = pc + p.prog_lengths[prog_id];
    uint8_t stack[RPN_STACK_CAP];
    int sp = 0;
    for (; pc < end; ++pc) {
        uint32_t inst = p.rpn_stream[pc];
        uint32_t op = inst & 0xFFu;
        uint32_t a = (inst >> 8) & 0xFFFu;
        uint32_t b = (inst >> 20) & 0xFFFu;
        switch (op) {
            case OP_JZ_KEEP:
                if (!stack[sp - 1]) { pc += (inst >> 8); } else { --sp; }
                break;
            case OP_JNZ_KEEP:
                if (stack[sp - 1]) { pc += (inst >> 8); } else { --sp; }
                break;
            case OP_CONST_FALSE: stack[sp++] = 0; break;
            case OP_CONST_TRUE:  stack[sp++] = 1; break;
            case OP_NOT:         stack[sp - 1] = !stack[sp - 1]; break;
            case OP_AND:         { uint8_t rhs = stack[--sp]; stack[sp - 1] = (stack[sp - 1] && rhs); break; }
            case OP_OR:          { uint8_t rhs = stack[--sp]; stack[sp - 1] = (stack[sp - 1] || rhs); break; }
            case OP_ITEM_GTE:    stack[sp++] = (inv[a] >= b) ? 1 : 0; break;
            case OP_IS_AGE:      stack[sp++] = (age == a) ? 1 : 0; break;
            case OP_TOD:         stack[sp++] = ((age == 0u) ? tod_c : tod_a) ? 1 : 0; break;
            case OP_HAS_BOTTLE: {
                uint8_t any_b = 0;
                for (uint32_t i = 0; i < h.num_bottles; ++i) {
                    if (inv[p.bottle_ids[i]] > 0) { any_b = 1; break; }
                }
                stack[sp++] = any_b;
                break;
            }
            case OP_HEARTS_GTE: {
                uint32_t pieces = (uint32_t)inv[h.poh_id] + (uint32_t)inv[h.poh_tcg_id];
                uint32_t hearts = 3u + (uint32_t)inv[h.heart_container_id] + (pieces >> 2);
                stack[sp++] = (hearts >= b) ? 1 : 0;
                break;
            }
            case OP_STONES_GTE: {
                uint32_t c = 0;
                for (uint32_t i = 0; i < h.num_stones; ++i) if (inv[p.stone_ids[i]] > 0) ++c;
                stack[sp++] = (c >= b) ? 1 : 0;
                break;
            }
            case OP_MEDALLIONS_GTE: {
                uint32_t c = 0;
                for (uint32_t i = 0; i < h.num_medallions; ++i) if (inv[p.medallion_ids[i]] > 0) ++c;
                stack[sp++] = (c >= b) ? 1 : 0;
                break;
            }
            case OP_REWARDS_GTE: {
                uint32_t c = 0;
                for (uint32_t i = 0; i < h.num_stones; ++i) if (inv[p.stone_ids[i]] > 0) ++c;
                for (uint32_t i = 0; i < h.num_medallions; ++i) if (inv[p.medallion_ids[i]] > 0) ++c;
                stack[sp++] = (c >= b) ? 1 : 0;
                break;
            }
            case OP_AT_REGION: {
                bool ok = false;
                if (bit_get(r_child, a) && eval_rpn_leaf(h, p, b, inv, tod_c, tod_a, 0u)) ok = true;
                else if (bit_get(r_adult, a) && eval_rpn_leaf(h, p, b, inv, tod_c, tod_a, 1u)) ok = true;
                stack[sp++] = ok ? 1 : 0;
                break;
            }
            default:
                stack[sp++] = 0;
                break;
        }
    }
    return sp > 0 && stack[sp - 1] != 0;
}

// Lookup item at pid dynamically from base_place_items + ll_placed (saves 8 KB shared memory!)
__device__ __forceinline__ uint16_t lookup_place_item(
    const ArchHeader& h,
    const ArchPointers& p,
    const uint16_t* base_items,
    const uint16_t* ll_placed,
    uint32_t pid,
    bool before_adult
) {
    uint16_t it = base_items[pid];
    if (before_adult && it == h.time_travel_id) return NONE_ITEM;
    return it;
}

// Cooperative 128-thread block sweep! Every thread in the block MUST call this together.
__device__ void block_sweep(
    const ArchHeader& h,
    const ArchPointers& p,
    SharedSeedState& s,
    bool use_remaining_assumed,
    bool before_adult,
    uint32_t* out_col_bits
) {
    const uint32_t tid = threadIdx.x;
    const uint32_t pwords = (h.num_places + 31u) >> 5;

    for (uint32_t i = tid; i < h.num_items; i += BLOCK_THREADS) {
        s.inv[i] = p.starting_counts[i];
    }
    for (uint32_t i = tid; i < REG_WORDS; i += BLOCK_THREADS) {
        s.r_child[i] = 0u;
        s.r_adult[i] = 0u;
    }
    for (uint32_t i = tid; i < pwords; i += BLOCK_THREADS) {
        out_col_bits[i] = 0u;
    }
    bool rpn_has_not = false;
    // Check if any rule uses OP_NOT (if none, all rules are strictly monotonic!)
    __shared__ uint32_t s_has_not;
    if (tid == 0) {
        s.tod_c = 0u;
        s.tod_a = 0u;
        s.spheres_out = 0u;
        s_has_not = 0u;
    }
    __syncthreads();
    for (uint32_t pc = tid; pc < h.rpn_len; pc += BLOCK_THREADS) {
        if ((p.rpn_stream[pc] & 0xFFu) == OP_NOT) { rpn_has_not = true; break; }
    }
    if (rpn_has_not) atomicOr(&s_has_not, 1u);
    for (uint32_t vm = tid; vm < h.num_vmems; vm += BLOCK_THREADS) {
        s.vmem_val[vm] = 0u;
    }
    for (uint32_t ll = tid; ll < h.num_logic_locs; ll += BLOCK_THREADS) {
        s.ll_sphere[ll] = 0u;
    }
    __syncthreads();
    const bool monotonic_rules = (s_has_not == 0u);
    uint32_t sphere_idx = 0u;

    if (tid == 0) {
        if (use_remaining_assumed) {
            for (uint32_t u = 0; u < h.num_unique_prog; ++u) {
                uint16_t c = s.remaining_u[u];
                if (c > 0) s.inv[p.unique_prog_items[u]] += c;
            }
        }
        if (before_adult) {
            s.inv[h.time_travel_id] = 0;
        }
        for (uint32_t b = 0; b < h.num_bundles; ++b) {
            uint32_t src = p.bundle_triples[b * 3 + 0];
            uint32_t dst = p.bundle_triples[b * 3 + 1];
            uint32_t mult = p.bundle_triples[b * 3 + 2];
            if (s.inv[src] > 0) {
                s.inv[dst] += (uint16_t)(mult * (uint32_t)s.inv[src]);
            }
        }
        s.r_child[h.root_region_id >> 5] |= (1u << (h.root_region_id & 31u));
        s.r_adult[h.root_region_id >> 5] |= (1u << (h.root_region_id & 31u));
    }
    __syncthreads();

    while (true) {
        // 1. Cooperative region + event fixed-point expansion across 128 threads
        while (true) {
            if (tid == 0) s.step_changed = 0u;
            __syncthreads();

            bool local_change = false;
            bool tc = (s.tod_c != 0u);
            bool ta = (s.tod_a != 0u);

            for (uint32_t reg = tid; reg < h.num_regions; reg += BLOCK_THREADS) {
                bool rc = bit_get(s.r_child, reg);
                bool ra = bit_get(s.r_adult, reg);
                if (!rc && !ra) continue;

                if (p.time_region_flags[reg]) {
                    if (rc && !tc) { atomicOr(&s.tod_c, 1u); local_change = true; }
                    if (ra && !ta) { atomicOr(&s.tod_a, 1u); local_change = true; }
                }

                uint32_t e0 = p.exit_offsets[reg];
                uint32_t e1 = p.exit_offsets[reg + 1];
                for (uint32_t ei = e0; ei < e1; ++ei) {
                    uint32_t tgt = p.exit_targets[ei];
                    uint32_t prog = p.exit_progs[ei];
                    if (rc && !bit_get(s.r_child, tgt) &&
                        eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 0u)) {
                        bit_set_atomic(s.r_child, tgt);
                        local_change = true;
                    }
                    if (ra && !bit_get(s.r_adult, tgt) &&
                        eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 1u)) {
                        bit_set_atomic(s.r_adult, tgt);
                        local_change = true;
                    }
                }

                uint32_t ev0 = p.event_offsets[reg];
                uint32_t ev1 = p.event_offsets[reg + 1];
                for (uint32_t evi = ev0; evi < ev1; ++evi) {
                    uint32_t ev_it = p.event_items[evi];
                    if (s.inv[ev_it] < 1) {
                        uint32_t prog = p.event_progs[evi];
                        if ((rc && eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 0u)) ||
                            (ra && eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 1u))) {
                            s.inv[ev_it] = 1;
                            local_change = true;
                        }
                    }
                }
            }
            if (local_change) atomicOr(&s.step_changed, 1u);
            __syncthreads();
            if (s.step_changed == 0u) break;
        }

        // 2. Precompute ALL virtual members 128-way in parallel!
        bool tc = (s.tod_c != 0u);
        bool ta = (s.tod_a != 0u);
        for (uint32_t vm = tid; vm < h.num_vmems; vm += BLOCK_THREADS) {
            if (monotonic_rules && s.vmem_val[vm] != 0u) continue;
            uint8_t kind = p.vmem_kinds[vm];
            uint32_t a0 = p.vmem_arg0[vm];
            uint32_t a1 = p.vmem_arg1[vm];
            uint32_t a2 = p.vmem_arg2[vm];
            bool ok = false;
            if (kind == VMEM_VRULE) {
                ok = eval_rpn(h, p, a0, s.inv, s.r_child, s.r_adult, tc, ta, 0u);
            } else if (kind == VMEM_SOULS) {
                ok = true;
                for (uint32_t k = a0; k < a0 + a1; ++k) {
                    if (s.inv[p.soul_req_pool[k]] < 1) { ok = false; break; }
                }
            } else if (kind == VMEM_REGION) {
                if (a1 == 0u) ok = bit_get(s.r_child, a0);
                else if (a1 == 1u) ok = bit_get(s.r_adult, a0);
                else ok = bit_get(s.r_child, a0) || bit_get(s.r_adult, a0);
            } else if (kind == VMEM_APLOC) {
                for (uint32_t k = a0; k < a0 + a1 && !ok; ++k) {
                    uint32_t reg = p.aploc_rule_regs[k];
                    uint32_t prog = p.aploc_rule_progs[k];
                    if (a2 != 1u && bit_get(s.r_child, reg) &&
                        eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 0u)) {
                        ok = true;
                        break;
                    }
                    if (a2 != 0u && bit_get(s.r_adult, reg) &&
                        eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 1u)) {
                        ok = true;
                        break;
                    }
                }
            }
            s.vmem_val[vm] = ok ? 1u : 0u;
        }
        for (uint32_t i = tid; i < pwords; i += BLOCK_THREADS) s.new_bits[i] = 0u;
        if (tid == 0) s.any_new = 0u;
        __syncthreads();

        // 3. Collect newly reachable region locations, virtual locations, and virtual rules 128-way!
        bool thread_new = false;
        for (uint32_t reg = tid; reg < h.num_regions; reg += BLOCK_THREADS) {
            bool rc = bit_get(s.r_child, reg);
            bool ra = bit_get(s.r_adult, reg);
            if (!rc && !ra) continue;
            uint32_t l0 = p.reg_loc_offsets[reg];
            uint32_t l1 = p.reg_loc_offsets[reg + 1];
            for (uint32_t li = l0; li < l1; ++li) {
                uint32_t pid = p.reg_loc_place_ids[li];
                if (bit_get(out_col_bits, pid)) continue;
                uint32_t prog = p.reg_loc_progs[li];
                if ((rc && eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 0u)) ||
                    (ra && eval_rpn(h, p, prog, s.inv, s.r_child, s.r_adult, tc, ta, 1u))) {
                    bit_set_atomic(s.new_bits, pid);
                    thread_new = true;
                }
            }
        }

        for (uint32_t vi = tid; vi < h.num_virts; vi += BLOCK_THREADS) {
            uint32_t pid = p.virt_place_ids[vi];
            if (bit_get(out_col_bits, pid)) continue;
            uint32_t m0 = p.virt_mem_offsets[vi];
            uint32_t m1 = p.virt_mem_offsets[vi + 1];
            bool all_ok = true;
            for (uint32_t mi = m0; mi < m1; ++mi) {
                if (s.vmem_val[p.virt_mem_indices[mi]] == 0u) {
                    all_ok = false;
                    break;
                }
            }
            if (all_ok) {
                bit_set_atomic(s.new_bits, pid);
                thread_new = true;
            }
        }

        for (uint32_t vri = tid; vri < h.num_vrules; vri += BLOCK_THREADS) {
            uint32_t pid = p.vrule_place_ids[vri];
            if (bit_get(out_col_bits, pid)) continue;
            if (eval_rpn(h, p, p.vrule_progs[vri], s.inv, s.r_child, s.r_adult, tc, ta, 0u)) {
                bit_set_atomic(s.new_bits, pid);
                thread_new = true;
            }
        }

        if (thread_new) atomicOr(&s.any_new, 1u);
        __syncthreads();
        if (s.any_new == 0u) break;

        // 4. Commit sphere: merge new_bits into out_col_bits, tag ll_sphere, and grant items
        ++sphere_idx;
        uint8_t sp_u8 = (sphere_idx < 255u) ? (uint8_t)sphere_idx : 255u;
        for (uint32_t w = tid; w < pwords; w += BLOCK_THREADS) {
            out_col_bits[w] |= s.new_bits[w];
        }
        for (uint32_t ll = tid; ll < h.num_logic_locs; ll += BLOCK_THREADS) {
            if (bit_get(s.new_bits, p.logic_loc_place_ids[ll])) {
                s.ll_sphere[ll] = sp_u8;
            }
        }
        if (tid == 0) {
            s.spheres_out = (uint16_t)sphere_idx;
            // Base place items — scan non-zero 32-bit words only!
            for (uint32_t w = 0; w < pwords; ++w) {
                uint32_t mask = s.new_bits[w];
                while (mask != 0u) {
                    int bit = __ffs((int)mask) - 1;
                    mask &= (mask - 1u);
                    uint32_t pid = (w << 5) + (uint32_t)bit;
                    if (pid >= h.num_places) break;
                    uint16_t it = lookup_place_item(h, p, p.base_place_items, s.ll_placed, pid, before_adult);
                    if (it != NONE_ITEM) {
                        s.inv[it] += 1;
                        for (uint32_t b = 0; b < h.num_bundles; ++b) {
                            if (p.bundle_triples[b * 3 + 0] == it) {
                                s.inv[p.bundle_triples[b * 3 + 1]] += (uint16_t)p.bundle_triples[b * 3 + 2];
                            }
                        }
                    }
                }
            }
            // Shuffled logic_location items
            for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                uint16_t it = s.ll_placed[ll];
                if (it == NONE_ITEM || (before_adult && it == h.time_travel_id)) continue;
                uint32_t pid = p.logic_loc_place_ids[ll];
                if (bit_get(s.new_bits, pid)) {
                    s.inv[it] += 1;
                    for (uint32_t b = 0; b < h.num_bundles; ++b) {
                        if (p.bundle_triples[b * 3 + 0] == it) {
                            s.inv[p.bundle_triples[b * 3 + 1]] += (uint16_t)p.bundle_triples[b * 3 + 2];
                        }
                    }
                }
            }
        }
        __syncthreads();
    }
}

__global__ void cuda_verify_sweep_kernel(
    ArchHeader h,
    ArchPointers p,
    const uint16_t* in_ll_placed,
    uint32_t before_adult,
    uint32_t* out_collected_bits,
    uint32_t* out_meta
) {
    if (blockIdx.x != 0) return;
    __shared__ SharedSeedState s;
    for (uint32_t i = threadIdx.x; i < h.num_logic_locs; i += BLOCK_THREADS) {
        s.ll_placed[i] = in_ll_placed[i];
    }
    __syncthreads();

    block_sweep(h, p, s, false, before_adult != 0u, s.col_bits);

    uint32_t pwords = (h.num_places + 31u) >> 5;
    for (uint32_t w = threadIdx.x; w < pwords; w += BLOCK_THREADS) {
        out_collected_bits[w] = s.col_bits[w];
    }
    if (threadIdx.x == 0) {
        out_meta[0] = (uint32_t)s.spheres_out;
        out_meta[1] = (s.inv[h.triforce_id] > 0) ? 1u : 0u;
    }
}

__global__ void cuda_fuzz_archetype_kernel(
    ArchHeader h,
    ArchPointers p,
    uint64_t base_rng_seed,
    uint32_t start_seed_offset,
    uint32_t num_seeds,
    uint32_t max_attempts,
    SphereTuneParams tune,
    SeedGpuResult* out_results
) {
    __shared__ SharedSeedState s;
    __shared__ uint32_t sh_ctrl[8]; // [0]=cmd (0=done_seed, 1=sweep_rem, 2=sweep_plain, 3=sweep_ba), ...
    const uint32_t tid = threadIdx.x;

    // Precompute empty-placement sweep once per block
    for (uint32_t i = tid; i < h.num_logic_locs; i += BLOCK_THREADS) s.ll_placed[i] = NONE_ITEM;
    __syncthreads();
    block_sweep(h, p, s, false, false, s.base_collected);

    const uint32_t k_runs = (tune.enabled != 0u && tune.best_of_k > 1u && tune.target_spheres > 0u)
                            ? ((tune.best_of_k <= 4u) ? tune.best_of_k : 4u)
                            : 1u;

    // Each block processes seeds in grid-stride steps: 1 block = 1 seed at a time!
    for (uint32_t s_idx = blockIdx.x; s_idx < num_seeds; s_idx += gridDim.x) {
        SeedGpuResult best_res;
        bool have_best = false;
        uint32_t best_dist = 0xFFFFFFFFu;

        for (uint32_t k_idx = 0; k_idx < k_runs; ++k_idx) {
        uint64_t rng = base_rng_seed
                       ^ ((uint64_t)(start_seed_offset + s_idx + 1u) * 0x9E3779B97F4A7C15ULL)
                       ^ ((uint64_t)k_idx * 0xBF58476D1CE4E5B9ULL);
        if (tid == 0) splitmix64(rng);

        SeedGpuResult res;
        if (tid == 0) {
            res.ok = 0;
            res.fail_code = 2;
            res.attempts = 0;
            res.swaps = 0;
            res.spheres = 0;
            res.unreachable_count = 0;
            res.bottleneck_u_idx = 0xFFFFu;
            res.first_missing_ll = 0xFFFFu;
            res.pad = 0;
        }

        for (uint32_t attempt = 0; attempt < max_attempts; ++attempt) {
            __syncthreads();
            if (tid == 0) {
                res.attempts = (uint16_t)(attempt + 1u);
                res.swaps = 0;
                sh_ctrl[0] = 0u;
            }
            for (uint32_t i = tid; i < h.num_logic_locs; i += BLOCK_THREADS) s.ll_placed[i] = NONE_ITEM;
            __syncthreads();

            if (tid == 0) {
                for (uint32_t ci = 0; ci < h.num_castle_junk; ++ci) {
                    s.ll_placed[p.castle_junk_indices[ci]] = (uint16_t)h.castle_junk_item_id;
                }
                bool failed = false;
                for (uint32_t rdi = 0; rdi < h.num_non_prog_rd; ++rdi) {
                    uint32_t it_id = p.non_prog_rd_items[rdi];
                    const uint32_t* emask = &p.non_prog_rd_elig_masks[rdi * h.mask_words];
                    uint32_t n_deep = 0;
                    uint32_t n_any = 0;
                    for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                        if (s.ll_placed[ll] == NONE_ITEM && bit_get(emask, ll)) {
                            if (!bit_get(s.base_collected, p.logic_loc_place_ids[ll])) {
                                s.cand_buf[n_deep++] = (uint16_t)ll;
                            }
                            ++n_any;
                        }
                    }
                    if (n_any == 0) { failed = true; res.fail_code = 1; break; }
                    if (n_deep > 0) {
                        s.ll_placed[s.cand_buf[rng_below(rng, n_deep)]] = (uint16_t)it_id;
                    } else {
                        uint32_t k = 0;
                        for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                            if (s.ll_placed[ll] == NONE_ITEM && bit_get(emask, ll)) s.cand_buf[k++] = (uint16_t)ll;
                        }
                        s.ll_placed[s.cand_buf[rng_below(rng, k)]] = (uint16_t)it_id;
                    }
                }
                if (failed) {
                    sh_ctrl[0] = 99u; // next attempt
                } else {
                    int32_t sign = ((attempt & 1u) != 0u) ? -1 : 1;
                    bool flat_witness = false;
                    if (tune.enabled != 0u) {
                        if (tune.witness_mode == 1u) sign = 1;
                        else if (tune.witness_mode == 2u) sign = -1;
                        else if (tune.witness_mode == 3u) flat_witness = true;
                    }
                    for (uint32_t u = 0; u < h.num_unique_prog; ++u) s.remaining_u[u] = 0;
                    uint32_t n_prog = h.num_prog_items;
                    for (uint32_t pi = 0; pi < n_prog; ++pi) {
                        uint16_t u = p.prog_items[pi];
                        s.order_buf[pi] = u;
                        s.remaining_u[u] += 1;
                    }
                    for (uint32_t i = n_prog; i > 1; --i) {
                        uint32_t j = rng_below(rng, i);
                        uint16_t tmp = s.order_buf[i - 1];
                        s.order_buf[i - 1] = s.order_buf[j];
                        s.order_buf[j] = tmp;
                    }
                    for (uint32_t pi = 0; pi < n_prog; ++pi) {
                        uint16_t u = s.order_buf[pi];
                        int32_t e_len = (int32_t)p.unique_prog_elig_len[u];
                        int32_t w_len = (int32_t)p.unique_prog_witness_len[u];
                        int32_t b0, b1, b2;
                        if (flat_witness) {
                            b0 = p.unique_prog_restricted[u] ? 0 : 1;
                            b1 = p.unique_prog_restricted[u] ? (e_len / 4) : 0;
                            b2 = 0;
                        } else if (p.unique_prog_restricted[u]) {
                            b0 = 0; b1 = e_len / 4; b2 = sign * (w_len / 2);
                        } else if (e_len < (int32_t)h.num_logic_locs - 2) {
                            b0 = 1; b1 = e_len / 8; b2 = sign * (w_len / 6);
                        } else {
                            b0 = 2; b1 = sign * (w_len / 8); b2 = 0;
                        }
                        s.sort_key[pi] = (b0 << 22) + (b1 << 11) + (b2 + 1024);
                    }
                    for (uint32_t i = 1; i < n_prog; ++i) {
                        int32_t key = s.sort_key[i];
                        uint16_t val = s.order_buf[i];
                        int32_t j = (int32_t)i - 1;
                        while (j >= 0 && s.sort_key[j] > key) {
                            s.sort_key[j + 1] = s.sort_key[j];
                            s.order_buf[j + 1] = s.order_buf[j];
                            --j;
                        }
                        s.sort_key[j + 1] = key;
                        s.order_buf[j + 1] = val;
                    }
                    for (uint32_t pi = 0; pi < n_prog; ++pi) s.todo_ring[pi] = s.order_buf[pi];
                    sh_ctrl[1] = 0u;      // q_head
                    sh_ctrl[2] = n_prog;  // q_tail
                    sh_ctrl[3] = 0u;      // swaps
                    sh_ctrl[4] = 0xFFFFFFFFu; // last_evicted_ll
                    sh_ctrl[5] = n_prog;  // rem_total
                }
            }
            __syncthreads();
            uint32_t c_init = sh_ctrl[0];
            __syncthreads();
            if (c_init == 99u) continue;

            // Fail fast on unlucky random orderings (24 swaps max before fresh bucket shuffle)
            // so 1 straggler seed never holds up 335 completed blocks on the GPU!
            uint32_t max_swaps = 24u;

            // Cooperative Assumed-Fill Loop: thread 0 drives decisions, all 128 threads execute block_sweep!
            while (true) {
                if (tid == 0) {
                    uint32_t qh = sh_ctrl[1];
                    uint32_t qt = sh_ctrl[2];
                    if (qh == qt) {
                        sh_ctrl[0] = 10u; // queue finished -> go to final verification!
                    } else {
                        uint16_t u = s.todo_ring[qh];
                        sh_ctrl[1] = (qh + 1u) & (TODO_CAP - 1u);
                        s.remaining_u[u] -= 1;
                        sh_ctrl[5] -= 1u;
                        sh_ctrl[6] = (uint32_t)u;
                        sh_ctrl[0] = 1u; // run sweep with remaining_u into col_bits
                    }
                }
                __syncthreads();
                uint32_t c_step = sh_ctrl[0];
                __syncthreads();
                if (c_step == 10u) break;

                block_sweep(h, p, s, true, false, s.col_bits);

                if (tid == 0) {
                    uint16_t u = (uint16_t)sh_ctrl[6];
                    uint32_t item_id = p.unique_prog_items[u];
                    const uint32_t* emask = &p.unique_prog_elig_masks[(uint32_t)u * h.mask_words];

                    uint32_t n_cands = 0;
                    for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                        if (s.ll_placed[ll] == NONE_ITEM && bit_get(emask, ll) &&
                            bit_get(s.col_bits, p.logic_loc_place_ids[ll])) {
                            s.cand_buf[n_cands++] = (uint16_t)ll;
                        }
                    }

                    if (h.total_traps > 0 && n_cands > 0) {
                        bool item_tl_only = true;
                        for (uint32_t w = 0; w < h.mask_words; ++w) {
                            if ((emask[w] & ~p.trap_loc_mask[w]) != 0u) { item_tl_only = false; break; }
                        }
                        if (!item_tl_only) {
                            uint32_t free_tl = 0;
                            for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                                if (s.ll_placed[ll] == NONE_ITEM && bit_get(p.trap_loc_mask, ll)) ++free_tl;
                            }
                            uint32_t rem_tl_only = 0;
                            for (uint32_t u2 = 0; u2 < h.num_unique_prog; ++u2) {
                                if (s.remaining_u[u2] == 0) continue;
                                const uint32_t* em2 = &p.unique_prog_elig_masks[u2 * h.mask_words];
                                bool tl_only2 = true;
                                for (uint32_t w = 0; w < h.mask_words; ++w) {
                                    if ((em2[w] & ~p.trap_loc_mask[w]) != 0u) { tl_only2 = false; break; }
                                }
                                if (tl_only2) rem_tl_only += s.remaining_u[u2];
                            }
                            if (free_tl <= h.total_traps + rem_tl_only) {
                                uint32_t out_k = 0;
                                for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                    uint16_t cand_ll = s.cand_buf[ci];
                                    if (!bit_get(p.trap_loc_mask, cand_ll)) s.cand_buf[out_k++] = cand_ll;
                                }
                                if (out_k > 0) n_cands = out_k;
                            }
                        }
                    }

                    if (n_cands > 0) {
                        if (tune.enabled == 0u) {
                            // Exact baseline: prefer locations outside base_collected while remaining > 0
                            if (sh_ctrl[5] > 0 && sh_ctrl[3] == 0) {
                                uint32_t n_deep = 0;
                                for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                    uint16_t cand_ll = s.cand_buf[ci];
                                    if (!bit_get(s.base_collected, p.logic_loc_place_ids[cand_ll])) {
                                        s.cand_buf[n_deep++] = cand_ll;
                                    }
                                }
                                if (n_deep > 0) n_cands = n_deep;
                            }
                        } else if (sh_ctrl[3] == 0 && n_cands > 1) {
                            // 1. Optional Sphere-0 progression cap
                            if (tune.sphere0_prog_cap > 0u && sh_ctrl[5] > 0) {
                                uint32_t s0_used = 0;
                                for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                                    uint16_t cur_it = s.ll_placed[ll];
                                    if (cur_it != NONE_ITEM && cur_it != h.castle_junk_item_id &&
                                        bit_get(s.base_collected, p.logic_loc_place_ids[ll])) {
                                        ++s0_used;
                                    }
                                }
                                if (s0_used >= tune.sphere0_prog_cap) {
                                    uint32_t n_non_s0 = 0;
                                    for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                        uint16_t cand_ll = s.cand_buf[ci];
                                        if (!bit_get(s.base_collected, p.logic_loc_place_ids[cand_ll])) {
                                            s.cand_buf[n_non_s0++] = cand_ll;
                                        }
                                    }
                                    if (n_non_s0 > 0) n_cands = n_non_s0;
                                }
                            }

                            // 2. Probabilistic sphere routing mode filter
                            bool apply_bias = (tune.deep_bias_pct >= 100u) ||
                                              (tune.deep_bias_pct > 0u && rng_below(rng, 100u) < tune.deep_bias_pct);
                            if (apply_bias && n_cands > 1) {
                                if (tune.routing_mode == 1u) {
                                    // SPHERE_MODE_FLAT_OPEN: prefer earliest reachable sphere while keeping 6 Sphere-0 reserve slots
                                    uint32_t s0_free = 0;
                                    for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                                        if (s.ll_placed[ll] == NONE_ITEM && bit_get(s.base_collected, p.logic_loc_place_ids[ll])) {
                                            ++s0_free;
                                        }
                                    }
                                    uint8_t min_sp = 255u;
                                    for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                        uint16_t cand_ll = s.cand_buf[ci];
                                        if (s0_free <= 6u && bit_get(s.base_collected, p.logic_loc_place_ids[cand_ll])) continue;
                                        uint8_t sp = s.ll_sphere[cand_ll];
                                        if (sp > 0u && sp < min_sp) min_sp = sp;
                                    }
                                    if (min_sp < 255u) {
                                        uint32_t n_flat = 0;
                                        for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                            uint16_t cand_ll = s.cand_buf[ci];
                                            if (s0_free <= 6u && bit_get(s.base_collected, p.logic_loc_place_ids[cand_ll])) continue;
                                            uint8_t sp = s.ll_sphere[cand_ll];
                                            if (sp > 0u && sp <= (uint8_t)(min_sp + 1u)) {
                                                s.cand_buf[n_flat++] = cand_ll;
                                            }
                                        }
                                        if (n_flat > 0) n_cands = n_flat;
                                    }
                                } else if (tune.routing_mode == 2u) {
                                    // SPHERE_MODE_FRONTIER_DEEP: prefer non-base_collected AND highest reachable frontier sphere
                                    if (sh_ctrl[5] > 0) {
                                        uint32_t n_deep = 0;
                                        for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                            uint16_t cand_ll = s.cand_buf[ci];
                                            if (!bit_get(s.base_collected, p.logic_loc_place_ids[cand_ll])) {
                                                s.cand_buf[n_deep++] = cand_ll;
                                            }
                                        }
                                        if (n_deep > 0) n_cands = n_deep;
                                    }
                                    uint8_t max_sp = 0u;
                                    for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                        uint8_t sp = s.ll_sphere[s.cand_buf[ci]];
                                        if (sp > max_sp) max_sp = sp;
                                    }
                                    if (max_sp > 1u) {
                                        uint32_t n_tip = 0;
                                        for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                            uint16_t cand_ll = s.cand_buf[ci];
                                            if (s.ll_sphere[cand_ll] == max_sp) {
                                                s.cand_buf[n_tip++] = cand_ll;
                                            }
                                        }
                                        if (n_tip == 0 && max_sp > 2u) {
                                            for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                                uint16_t cand_ll = s.cand_buf[ci];
                                                if (s.ll_sphere[cand_ll] >= (uint8_t)(max_sp - 1u)) {
                                                    s.cand_buf[n_tip++] = cand_ll;
                                                }
                                            }
                                        }
                                        if (n_tip > 0) n_cands = n_tip;
                                    }
                                } else {
                                    // SPHERE_MODE_STANDARD with variable deep_bias_pct
                                    if (sh_ctrl[5] > 0) {
                                        uint32_t n_deep = 0;
                                        for (uint32_t ci = 0; ci < n_cands; ++ci) {
                                            uint16_t cand_ll = s.cand_buf[ci];
                                            if (!bit_get(s.base_collected, p.logic_loc_place_ids[cand_ll])) {
                                                s.cand_buf[n_deep++] = cand_ll;
                                            }
                                        }
                                        if (n_deep > 0) n_cands = n_deep;
                                    }
                                }
                            }
                        }
                        s.ll_placed[s.cand_buf[rng_below(rng, n_cands)]] = (uint16_t)item_id;
                        sh_ctrl[0] = 0u; // placed cleanly!
                    } else if (sh_ctrl[3] < max_swaps) {
                        // Swap / relocation eviction (matching full_randomizer.py lines 1634-1682)
                        uint32_t n_swap = 0;
                        for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                            uint16_t cur_it = s.ll_placed[ll];
                            if (cur_it == NONE_ITEM || cur_it == h.castle_junk_item_id || cur_it == item_id) continue;
                            if (ll == sh_ctrl[4]) continue;
                            if (!bit_get(emask, ll) || !bit_get(s.col_bits, p.logic_loc_place_ids[ll])) continue;
                            for (uint32_t u2 = 0; u2 < h.num_unique_prog; ++u2) {
                                if (p.unique_prog_items[u2] == cur_it) { s.cand_buf[n_swap++] = (uint16_t)ll; break; }
                            }
                        }
                        if (n_swap > 0) {
                            uint16_t g_swap = s.cand_buf[rng_below(rng, n_swap)];
                            uint16_t evicted_id = s.ll_placed[g_swap];
                            uint16_t ev_u = 0;
                            for (uint32_t u2 = 0; u2 < h.num_unique_prog; ++u2) {
                                if (p.unique_prog_items[u2] == evicted_id) { ev_u = (uint16_t)u2; break; }
                            }
                            s.ll_placed[g_swap] = (uint16_t)item_id;
                            s.remaining_u[ev_u] += 1;
                            sh_ctrl[5] += 1u;
                            uint32_t qt = sh_ctrl[2];
                            s.todo_ring[qt] = ev_u;
                            sh_ctrl[2] = (qt + 1u) & (TODO_CAP - 1u);
                            sh_ctrl[4] = g_swap;
                            sh_ctrl[3] += 1u;
                            sh_ctrl[0] = 0u;
                        } else {
                            // Relocate an unreachable placed progression item (lines 1658-1673)
                            uint32_t n_rel = 0;
                            for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                                uint16_t cur_it = s.ll_placed[ll];
                                if (cur_it == NONE_ITEM || cur_it == h.castle_junk_item_id || ll == sh_ctrl[4]) continue;
                                if (bit_get(s.col_bits, p.logic_loc_place_ids[ll])) continue;
                                for (uint32_t u2 = 0; u2 < h.num_unique_prog; ++u2) {
                                    if (p.unique_prog_items[u2] == cur_it) { s.cand_buf[n_rel++] = (uint16_t)ll; break; }
                                }
                            }
                            if (n_rel > 0) {
                                uint16_t g_rel = s.cand_buf[rng_below(rng, n_rel)];
                                uint16_t ev_id = s.ll_placed[g_rel];
                                s.ll_placed[g_rel] = NONE_ITEM;
                                uint16_t ev_u = 0;
                                for (uint32_t u2 = 0; u2 < h.num_unique_prog; ++u2) {
                                    if (p.unique_prog_items[u2] == ev_id) { ev_u = (uint16_t)u2; break; }
                                }
                                s.remaining_u[u] += 1;
                                s.remaining_u[ev_u] += 1;
                                sh_ctrl[5] += 2u;
                                uint32_t qh = (sh_ctrl[1] - 1u) & (TODO_CAP - 1u);
                                s.todo_ring[qh] = ev_u;
                                sh_ctrl[1] = qh;
                                uint32_t qt = sh_ctrl[2];
                                s.todo_ring[qt] = u;
                                sh_ctrl[2] = (qt + 1u) & (TODO_CAP - 1u);
                                sh_ctrl[4] = g_rel;
                                sh_ctrl[3] += 1u;
                                sh_ctrl[0] = 0u;
                            } else {
                                res.fail_code = 2;
                                res.bottleneck_u_idx = u;
                                sh_ctrl[0] = 99u; // failed attempt
                            }
                        }
                    } else {
                        res.fail_code = 2;
                        res.bottleneck_u_idx = u;
                        sh_ctrl[0] = 99u; // failed attempt
                    }
                }
                __syncthreads();
                uint32_t c_after = sh_ctrl[0];
                __syncthreads();
                if (c_after == 99u) break;
            }

            if (tid == 0) res.swaps = (uint16_t)sh_ctrl[3];
            uint32_t c_fill = sh_ctrl[0];
            __syncthreads();
            if (c_fill == 99u) continue;

            // Final independent verification sweeps!
            if (h.check_child_door) {
                block_sweep(h, p, s, false, true, s.col2_bits);
                if (tid == 0) {
                    bool door_ok = true;
                    for (uint32_t di = 0; di < h.num_door_goals; ++di) {
                        if (s.inv[p.door_goal_ids[di]] < 1) { door_ok = false; break; }
                    }
                    sh_ctrl[0] = door_ok ? 0u : 99u;
                    if (!door_ok) res.fail_code = 3;
                }
                __syncthreads();
                uint32_t c_door = sh_ctrl[0];
                __syncthreads();
                if (c_door == 99u) continue;
            }

            block_sweep(h, p, s, false, false, s.col_bits);
            if (tid == 0) {
                res.spheres = s.spheres_out;
                sh_ctrl[0] = 0u;
                if (s.inv[h.triforce_id] < 1) {
                    res.fail_code = 4;
                    sh_ctrl[0] = 99u;
                } else {
                    for (uint32_t si = 0; si < h.num_souls; ++si) {
                        if (s.inv[p.soul_ids[si]] < 1) {
                            res.fail_code = 5;
                            sh_ctrl[0] = 99u;
                            break;
                        }
                    }
                }
                if (sh_ctrl[0] == 0u && h.full_accessibility) {
                    uint16_t unreach = 0;
                    uint16_t first_miss = 0xFFFFu;
                    for (uint32_t ll = 0; ll < h.num_logic_locs; ++ll) {
                        if (!bit_get(s.col_bits, p.logic_loc_place_ids[ll])) {
                            if (unreach == 0) first_miss = (uint16_t)ll;
                            ++unreach;
                        }
                    }
                    res.unreachable_count = unreach;
                    res.first_missing_ll = first_miss;
                    if (unreach > 0) {
                        res.fail_code = 6;
                        sh_ctrl[0] = 99u;
                    }
                }
                if (sh_ctrl[0] == 0u) {
                    res.ok = 1;
                    res.fail_code = 0;
                    sh_ctrl[0] = 200u; // SUCCESS!
                }
            }
            __syncthreads();
            uint32_t c_fin = sh_ctrl[0];
            __syncthreads();
            if (c_fin == 200u) break;
        }

        if (tid == 0) {
            if (!have_best) {
                best_res = res;
                have_best = true;
                if (res.ok) {
                    uint32_t sp = (uint32_t)res.spheres;
                    best_dist = (sp > tune.target_spheres) ? (sp - tune.target_spheres) : (tune.target_spheres - sp);
                }
            } else if (res.ok) {
                uint32_t sp = (uint32_t)res.spheres;
                uint32_t dist = (sp > tune.target_spheres) ? (sp - tune.target_spheres) : (tune.target_spheres - sp);
                if (!best_res.ok || dist < best_dist) {
                    best_res = res;
                    best_dist = dist;
                }
            }
        }
        __syncthreads();
        } // end k_runs loop

        if (tid == 0) {
            out_results[s_idx] = best_res;
        }
        __syncthreads();
    }
}

// ---------------- Host C ABI Wrappers for Python ctypes ----------------

struct GpuContext {
    uint32_t max_blocks;
    uint8_t* d_arch_arena;
    size_t   arch_arena_cap;
    SeedGpuResult* h_pinned_results;
    SeedGpuResult* d_results;
    uint32_t max_results;
};

static ArchPointers unpack_arena_pointers(const ArchHeader& h, const uint8_t* base, const uint64_t* offsets) {
    ArchPointers p;
    p.bottle_ids                = (const uint32_t*)(base + offsets[0]);
    p.stone_ids                 = (const uint32_t*)(base + offsets[1]);
    p.medallion_ids             = (const uint32_t*)(base + offsets[2]);
    p.soul_ids                  = (const uint32_t*)(base + offsets[3]);
    p.door_goal_ids             = (const uint32_t*)(base + offsets[4]);
    p.bundle_triples            = (const uint32_t*)(base + offsets[5]);
    p.starting_counts           = (const uint16_t*)(base + offsets[6]);
    p.time_region_flags         = (const uint8_t*)(base + offsets[7]);
    p.exit_offsets              = (const uint32_t*)(base + offsets[8]);
    p.exit_targets              = (const uint32_t*)(base + offsets[9]);
    p.exit_progs                = (const uint32_t*)(base + offsets[10]);
    p.event_offsets             = (const uint32_t*)(base + offsets[11]);
    p.event_items               = (const uint32_t*)(base + offsets[12]);
    p.event_progs               = (const uint32_t*)(base + offsets[13]);
    p.reg_loc_offsets           = (const uint32_t*)(base + offsets[14]);
    p.reg_loc_place_ids         = (const uint32_t*)(base + offsets[15]);
    p.reg_loc_progs             = (const uint32_t*)(base + offsets[16]);
    p.vmem_kinds                = (const uint8_t*)(base + offsets[17]);
    p.vmem_arg0                 = (const uint32_t*)(base + offsets[18]);
    p.vmem_arg1                 = (const uint32_t*)(base + offsets[19]);
    p.vmem_arg2                 = (const uint32_t*)(base + offsets[20]);
    p.soul_req_pool             = (const uint32_t*)(base + offsets[21]);
    p.aploc_rule_regs           = (const uint32_t*)(base + offsets[22]);
    p.aploc_rule_progs          = (const uint32_t*)(base + offsets[23]);
    p.virt_place_ids            = (const uint32_t*)(base + offsets[24]);
    p.virt_mem_offsets          = (const uint32_t*)(base + offsets[25]);
    p.virt_mem_indices          = (const uint32_t*)(base + offsets[26]);
    p.vrule_place_ids           = (const uint32_t*)(base + offsets[27]);
    p.vrule_progs               = (const uint32_t*)(base + offsets[28]);
    p.base_place_items          = (const uint16_t*)(base + offsets[29]);
    p.logic_loc_place_ids       = (const uint32_t*)(base + offsets[30]);
    p.trap_loc_mask             = (const uint32_t*)(base + offsets[31]);
    p.castle_junk_indices       = (const uint32_t*)(base + offsets[32]);
    p.non_prog_rd_items         = (const uint32_t*)(base + offsets[33]);
    p.non_prog_rd_elig_masks    = (const uint32_t*)(base + offsets[34]);
    p.prog_items                = (const uint16_t*)(base + offsets[35]);
    p.unique_prog_items         = (const uint32_t*)(base + offsets[36]);
    p.unique_prog_elig_masks    = (const uint32_t*)(base + offsets[37]);
    p.unique_prog_witness_masks = (const uint32_t*)(base + offsets[38]);
    p.unique_prog_restricted    = (const uint8_t*)(base + offsets[39]);
    p.unique_prog_elig_len      = (const uint32_t*)(base + offsets[40]);
    p.unique_prog_witness_len   = (const uint32_t*)(base + offsets[41]);
    p.prog_offsets              = (const uint32_t*)(base + offsets[42]);
    p.prog_lengths              = (const uint32_t*)(base + offsets[43]);
    p.rpn_stream                = (const uint32_t*)(base + offsets[44]);
    return p;
}

extern "C" {

GpuContext* chaos_cuda_init(uint32_t max_threads, uint32_t max_results, char* gpu_name_out, int name_cap) {
    int count = 0;
    if (cudaGetDeviceCount(&count) != cudaSuccess || count <= 0) return nullptr;
    cudaDeviceProp prop;
    if (cudaGetDeviceProperties(&prop, 0) != cudaSuccess) return nullptr;
    if (gpu_name_out && name_cap > 0) {
        int i = 0;
        for (; i < name_cap - 1 && prop.name[i]; ++i) gpu_name_out[i] = prop.name[i];
        gpu_name_out[i] = 0;
    }

    GpuContext* ctx = new GpuContext();
    // Up to 4 blocks per SM across 84 SMs = 336 concurrent SRAM-resident seed blocks
    uint32_t hw_blocks = (uint32_t)prop.multiProcessorCount * 4u;
    ctx->max_blocks = (max_threads > hw_blocks) ? max_threads : hw_blocks;
    if (ctx->max_blocks > 1024u) ctx->max_blocks = 1024u;
    ctx->max_results = max_results;
    ctx->arch_arena_cap = 8 * 1024 * 1024;
    ctx->d_arch_arena = nullptr;
    ctx->h_pinned_results = nullptr;
    ctx->d_results = nullptr;

    if (cudaMalloc(&ctx->d_arch_arena, ctx->arch_arena_cap) != cudaSuccess) {
        delete ctx;
        return nullptr;
    }
    if (cudaHostAlloc(&ctx->h_pinned_results, (size_t)max_results * sizeof(SeedGpuResult), cudaHostAllocDefault) != cudaSuccess) {
        cudaFree(ctx->d_arch_arena);
        delete ctx;
        return nullptr;
    }
    if (cudaMalloc(&ctx->d_results, (size_t)max_results * sizeof(SeedGpuResult)) != cudaSuccess) {
        cudaFreeHost(ctx->h_pinned_results);
        cudaFree(ctx->d_arch_arena);
        delete ctx;
        return nullptr;
    }
    return ctx;
}

void chaos_cuda_free(GpuContext* ctx) {
    if (!ctx) return;
    if (ctx->d_results) cudaFree(ctx->d_results);
    if (ctx->h_pinned_results) cudaFreeHost(ctx->h_pinned_results);
    if (ctx->d_arch_arena) cudaFree(ctx->d_arch_arena);
    delete ctx;
}

int chaos_cuda_upload_archetype(GpuContext* ctx, const uint8_t* h_blob, size_t blob_bytes) {
    if (!ctx) return -1;
    cudaSetDevice(0);
    if (blob_bytes > ctx->arch_arena_cap) {
        cudaFree(ctx->d_arch_arena);
        ctx->arch_arena_cap = blob_bytes * 2;
        if (cudaMalloc(&ctx->d_arch_arena, ctx->arch_arena_cap) != cudaSuccess) return -2;
    }
    if (cudaMemcpy(ctx->d_arch_arena, h_blob, blob_bytes, cudaMemcpyHostToDevice) != cudaSuccess) return -3;
    return 0;
}

int chaos_cuda_verify_sweep(
    GpuContext* ctx,
    const ArchHeader* h_hdr,
    const uint64_t* h_offsets,
    const uint16_t* h_ll_placed,
    uint32_t before_adult,
    uint32_t* h_out_collected_bits,
    uint32_t* h_out_meta
) {
    if (!ctx) return -1;
    if (h_hdr->num_items > MAX_ITEMS || h_hdr->num_regions > MAX_REGIONS ||
        h_hdr->num_places > MAX_PLACES || h_hdr->num_logic_locs > MAX_LOGIC_LOCS ||
        h_hdr->num_vmems > MAX_VMEMS) {
        return -2;
    }
    ArchPointers p = unpack_arena_pointers(*h_hdr, ctx->d_arch_arena, h_offsets);
    uint16_t* d_ll = nullptr;
    uint32_t* d_col = nullptr;
    uint32_t* d_meta = nullptr;
    size_t ll_bytes = (size_t)h_hdr->num_logic_locs * sizeof(uint16_t);
    if (cudaMalloc(&d_ll, ll_bytes > 0 ? ll_bytes : 4) != cudaSuccess) return -3;
    if (cudaMalloc(&d_col, PLACE_WORDS * sizeof(uint32_t)) != cudaSuccess) { cudaFree(d_ll); return -4; }
    if (cudaMalloc(&d_meta, 2 * sizeof(uint32_t)) != cudaSuccess) { cudaFree(d_col); cudaFree(d_ll); return -5; }

    if (ll_bytes > 0) cudaMemcpy(d_ll, h_ll_placed, ll_bytes, cudaMemcpyHostToDevice);
    cuda_verify_sweep_kernel<<<1, BLOCK_THREADS>>>(*h_hdr, p, d_ll, before_adult, d_col, d_meta);
    cudaError_t err = cudaDeviceSynchronize();
    if (err == cudaSuccess) {
        cudaMemcpy(h_out_collected_bits, d_col, PLACE_WORDS * sizeof(uint32_t), cudaMemcpyDeviceToHost);
        cudaMemcpy(h_out_meta, d_meta, 2 * sizeof(uint32_t), cudaMemcpyDeviceToHost);
    }
    cudaFree(d_meta);
    cudaFree(d_col);
    cudaFree(d_ll);
    return (err == cudaSuccess) ? 0 : -6;
}

int chaos_cuda_run_batch(
    GpuContext* ctx,
    const ArchHeader* h_hdr,
    const uint64_t* h_offsets,
    uint64_t base_rng_seed,
    uint32_t start_seed_offset,
    uint32_t num_seeds,
    uint32_t max_attempts,
    const SphereTuneParams* h_tune,
    SeedGpuResult* h_out_results,
    float* out_kernel_ms
) {
    if (!ctx || num_seeds == 0 || num_seeds > ctx->max_results) return -1;
    cudaSetDevice(0);
    if (h_hdr->num_items > MAX_ITEMS || h_hdr->num_regions > MAX_REGIONS ||
        h_hdr->num_places > MAX_PLACES || h_hdr->num_logic_locs > MAX_LOGIC_LOCS ||
        h_hdr->num_vmems > MAX_VMEMS || h_hdr->num_unique_prog > MAX_UNIQUE_PROG ||
        h_hdr->num_prog_items >= TODO_CAP) {
        return -2;
    }

    SphereTuneParams tune = {0u, 100u, 0u, 0u, 0u, 1u, 0u};
    if (h_tune != nullptr) {
        tune = *h_tune;
    }

    ArchPointers p = unpack_arena_pointers(*h_hdr, ctx->d_arch_arena, h_offsets);
    uint32_t grid_blocks = (num_seeds < ctx->max_blocks) ? num_seeds : ctx->max_blocks;

    cudaEvent_t ev_start, ev_stop;
    cudaEventCreate(&ev_start);
    cudaEventCreate(&ev_stop);
    cudaEventRecord(ev_start);

    cuda_fuzz_archetype_kernel<<<grid_blocks, BLOCK_THREADS>>>(
        *h_hdr, p, base_rng_seed, start_seed_offset, num_seeds, max_attempts, tune, ctx->d_results
    );

    cudaEventRecord(ev_stop);
    cudaError_t err = cudaEventSynchronize(ev_stop);
    if (err != cudaSuccess) {
        cudaEventDestroy(ev_stop);
        cudaEventDestroy(ev_start);
        return -3;
    }
    float ms = 0.0f;
    cudaEventElapsedTime(&ms, ev_start, ev_stop);
    if (out_kernel_ms) *out_kernel_ms = ms;
    cudaEventDestroy(ev_stop);
    cudaEventDestroy(ev_start);

    size_t copy_bytes = (size_t)num_seeds * sizeof(SeedGpuResult);
    if (cudaMemcpy(ctx->h_pinned_results, ctx->d_results, copy_bytes, cudaMemcpyDeviceToHost) != cudaSuccess) {
        return -4;
    }
    memcpy(h_out_results, ctx->h_pinned_results, copy_bytes);
    return 0;
}

} // extern "C"
