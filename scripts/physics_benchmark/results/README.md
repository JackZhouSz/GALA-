# 3DISH V1 vs. V2 Physical Quality Benchmark

Paired full-scene mesh evaluation over all **20,791** unrotated base scenes across four sources, using Blender 5.0.1 and the same placement checker (`profile="centimeter"`, `acceptance="basic"`, no visual waivers).

Scenes with at least one detected physical issue dropped from **60.89% to 1.14%** (**98.13% relative reduction**), while geometry-only auto-passed scenes rose from **16.69% to 38.33%**.

## Detected Physical Issues (Scene-Level)

Each row counts scenes with at least one occurrence of that issue (categories can overlap).

| Issue | V1 | V2 | Change (pp) |
| :--- | ---: | ---: | ---: |
| Penetration (incl. walls) | 10,512 (50.56%) | 109 (0.52%) | -50.04 |
| Floating / unsupported | 4,651 (22.37%) | 128 (0.62%) | -21.75 |
| Below floor | 113 (0.54%) | 0 (0.00%) | -0.54 |
| Out of bounds (incl. ceiling) | 2,107 (10.13%) | 0 (0.00%) | -10.13 |
| **Any detected issue** | **12,659 (60.89%)** | **237 (1.14%)** | **-59.75** |

In V2, the remaining 237 scenes contain 121 penetration pairs (all involving rug-like assets) and 134 unsupported-object cases ([v2_flags.csv](v2_flags.csv)).

## Whole-Scene Checker Outcomes

Each scene falls into one mutually exclusive category:

| Outcome | V1 | V2 | Change (pp) |
| :--- | ---: | ---: | ---: |
| Auto-passed (geometry only) | 3,470 (16.69%) | 7,969 (38.33%) | +21.64 |
| Needs visual check | 4,683 (22.52%) | 12,585 (60.53%) | +38.01 |
| Needs repair | 12,638 (60.79%) | 237 (1.14%) | -59.65 |

*Note:* **Needs visual check** scenes have no repair-level issue, but include geometry that pure geometry checks leave for visual review (e.g., <1 cm shallow contacts, open-surface meshes, or soft items such as rugs and bedding). In V1, 21 scenes with only a floor intrusion are counted under `Below floor` above and `Needs visual check` here; in V2, all 12,585 scenes have none of the four physical issues.

## Breakdown by Source

| Source | Scenes | With Issue (V1) | With Issue (V2) | Auto-Passed (V1) | Auto-Passed (V2) |
| :--- | ---: | ---: | ---: | ---: | ---: |
| SSR-3DFRONT | 8,620 | 4,717 (54.72%) | 0 (0.00%) | 2,224 (25.80%) | 4,799 (55.67%) |
| Imaginarium | 137 | 118 (86.13%) | 18 (13.14%) | 0 (0.00%) | 3 (2.19%) |
| spatiallm | 11,734 | 7,720 (65.79%) | 214 (1.82%) | 1,219 (10.39%) | 3,127 (26.65%) |
| handcrafted | 300 | 104 (34.67%) | 5 (1.67%) | 27 (9.00%) | 40 (13.33%) |

## Files

- [Reproduction guide](../README.md) · [Pinned input hashes](../revisions.json)
- [summary.json](summary.json) · [scenes.csv](scenes.csv) · [v2_flags.csv](v2_flags.csv) · [reports.jsonl.gz](reports.jsonl.gz)
