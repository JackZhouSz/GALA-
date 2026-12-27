# 3DISH V1 and V2 mesh evaluation

**20,791 paired rooms · four sources · no rotation augmentation or visual waivers**

The share of scenes with at least one of the four physical flags fell from 60.89% to 1.14%, a **98.13% relative reduction**. The share directly accepted by the checker rose from 16.69% to 38.33%. An evidence-only scene still needs review. This difference matters especially for contact involving open meshes, carpets or other flexible materials.

## Checker decisions

Each scene contributes to exactly one row in this table. Changes are in percentage points.

| Whole-scene decision | V1 | V2 | Change |
| --- | ---: | ---: | ---: |
| Direct pass | 3,470 (16.69%) | 7,969 (38.33%) | +21.64 |
| Evidence only | 4,683 (22.52%) | 12,585 (60.53%) | +38.01 |
| Repair candidate, with or without additional evidence tasks | 12,638 (60.79%) | 237 (1.14%) | -59.65 |

For V2, only **237 scenes** triggered one or more of the four flags. The **12,585 evidence-only scenes** triggered none. For example, a mesh with open surfaces can leave the checker unable to establish whether a contact crosses solid material. Of the evidence-only scenes, 4,511 include `open_material_interior_unverified` and 2,076 include `soft_contact_review`. These groups can overlap. The [reproduction guide](../README.md) includes the checker and a four-source smoke test.

## Physical flags

Here the unit is a scene containing at least one flag. Categories overlap. The union includes the checker's repair candidates plus intrusions into the known z = 0 floor. The native checker groups floor intrusions under evidence tasks.

| Flag | V1 | V2 | Change |
| --- | ---: | ---: | ---: |
| Penetration, including walls | 10,512 (50.56%) | 109 (0.52%) | -50.04 |
| Missing upward support | 4,651 (22.37%) | 128 (0.62%) | -21.75 |
| Below floor | 113 (0.54%) | 0 (0.00%) | -0.54 |
| Out of bounds, including above room height | 2,107 (10.13%) | 0 (0.00%) | -10.13 |
| Any of the four | 12,659 (60.89%) | 237 (1.14%) | -59.75 |

Of the 20,791 scenes, **12,428** lost all four flags, **6** acquired a flag, **231** had a flag in both versions and **8,126** had none in either version. These transitions describe observed alarms. They are not independent physical ground truth.

The [V2 flag list](v2_flags.csv) contains 121 penetration pairs and 134 missing-support signals. All 121 pairs include a rug-like asset name. This name-based observation did not change any score. The six newly flagged scenes comprise one Imaginarium bathroom and five SpatialLM scenes. All six previously needed evidence. A further 20 scenes transitioned from direct pass to evidence only.

The original checker found 12,638 V1 repair candidates. There were 21 additional V1 scenes with a floor intrusion and no other monitored flag, bringing the union to 12,659. In V2 the checker still requests evidence in 12,585 scenes without a repair candidate, so the 1.14% flag rate must not be read as a 98.86% verified-clean rate.

| Dataset | Scenes | Any flag V1 | Any flag V2 | Direct pass V1 | Direct pass V2 |
| --- | ---: | ---: | ---: | ---: | ---: |
| SSR-3DFRONT | 8,620 | 4,717 (54.72%) | 0 (0.00%) | 2,224 (25.80%) | 4,799 (55.67%) |
| Imaginarium | 137 | 118 (86.13%) | 18 (13.14%) | 0 (0.00%) | 3 (2.19%) |
| spatiallm | 11,734 | 7,720 (65.79%) | 214 (1.82%) | 1,219 (10.39%) | 3,127 (26.65%) |
| handcrafted | 300 | 104 (34.67%) | 5 (1.67%) | 27 (9.00%) | 40 (13.33%) |

## Reproduction and interpretation

We ran Blender 5.0.1 with the same 1.8.2 checker on 284,909 V1 instances and 284,900 V2 instances. The two revisions share the same boundary polygons. V2 changes 105 room heights and corrects some zero dimensions. The comparison covers both object and room edits. It does not estimate the effect on model predictions.

Elapsed time between the first paired check and the last completed check was 37.2 minutes on a shared CPU server. This excludes obtaining assets, preparing templates and publishing results. We used the optional broad phase on 305 pairs of scenes with unusually dense assets. All 5,147 scenes with identical checker inputs produced matching decisions and evidence tasks across versions. Reversing the version order with caching disabled on one scene per source also produced identical decisions and evidence. All scenes must be present for aggregation to succeed.

See [method and reproduction instructions](../README.md), [machine-readable summary](summary.json), [per-scene counts](scenes.csv), and [checker decisions](reports.jsonl.gz). [Pinned public inputs and hashes](../revisions.json) identify the exact archives. The per-scene CSV lists the two statuses, counts, and whether a flag appeared. Review the compressed JSON lines for specific object pairs and evidence tasks.
