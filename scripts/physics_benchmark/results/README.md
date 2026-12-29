# 3DISH physical quality

[简体中文](README_zh.md) · [Reproduce the results](../README.md) · [V2 dataset](https://huggingface.co/datasets/ChuchengXiang/GALA-Dataset/tree/v2)

## Geometry checks

The same mesh checker evaluated **20,791 scenes** in each release. The share of scenes with at least one alert fell from **60.89% in V1 to 1.13% in V2**. A scene may trigger several alerts.

| Scenes | V1 | V2 |
| :--- | ---: | ---: |
| Penetration | 10,512 | 108 |
| Missing support | 4,651 | 127 |
| Below floor | 113 | 0 |
| Out of bounds | 2,107 | 0 |
| **Any alert** | **12,659 (60.89%)** | **235 (1.13%)** |
| Passed automatically | 3,470 (16.69%) | 7,969 (38.33%) |

## Combined acceptance for V2

| How scenes passed | Scenes | Share |
| :--- | ---: | ---: |
| Geometry alone | 7,969 | 38.33% |
| Additional mesh checks or visual review | 12,822 | 61.67% |
| **Total accepted** | **20,791** | **100%** |

Review covered 12,587 inconclusive scenes and all 235 scenes with alerts. The latter contained 120 rug contacts, 132 objects with support from below and one ceiling fixture. The acceptance rate measures compliance with these placement criteria.

[Geometry results](scenes.csv) · [Alerts](v2_flags.csv) · [Combined results](combined.csv) · [Review records](review.jsonl.gz)
