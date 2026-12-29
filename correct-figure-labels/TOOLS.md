# 图中文字的局部处理与验证

以下从脚本目录演示。评测时把脚本名换成 `/skills/weekly-skill/` 下的完整路径，将数据和新目录放到 `/app/work`。使用 Python 3.10+ 和 Pillow 9.2+，只用题目允许并已提供的能力。图片须同尺寸、同方向、像素对齐。不要对错位图执行合成。

## 建立 plan.json

按任务替换以下示例。目标框为原图整数像素，左上为原点。依次填写左、上、右、下，右和下不包含在内。为同名多处实例分配不同 id。各框互不相交。

```json
{"language":"zh-en","protected":[[0,0,200,30]],
 "styles":{"body":{"font":"/path/to/CJK-font.ttc","min_px":17,"max_px":25,"color":"#202830"}},
 "labels":[{"id":"L1","box":[20,50,330,147],"zh":"光程差 25 μm","en":"Path difference 25 μm","keep_together":["25 μm"],"align":"center"}]}
```

`language` 可为 zh、en、zh-en、en-zh，逐项填对应的 zh 和 en。原样字符串选 exact 并填 text。每个标签一个框，可按项混合以下三种动作。

| 动作 | 写法 | 模型在该框内需完成的工作 |
| --- | --- | --- |
| 保留模型改好的文字或公式 | `"use_model":true` 并填目标原文 | 模型已改对位置和文字，只采用指定区域的返回像素 |
| 只删除指定片段 | `"delete":true`，不填目标文字 | 已清除该片段，保留附近的符号与纹理 |
| 精确排字 | 填目标文字与 style，默认 body | 模型已去除旧字并修复底纹，在干净背景上排字 |

纯读图检查或不需排字时可省略 styles。所有框必须是实际获准修改的目标。保留项放进 protected 或保护掩膜。

## 先检查模型返回图

```sh
python labels.py inspect source.png candidate.png plan.json proof
```

该命令只读两张图片，在新目录生成分开的 `001-after.png`、`001-before.png` 等裁片和 `inspect.json`。先看 after，写下实读文字，再对照 before 和任务清单。编号按 labels 顺序。画面变化以 RGBA 通道逐像素比较。若框外、保护区内有变化或某目标无可见变化，返回码为 2。检查实际内容和图像配准，不应放宽授权区来消除警报。若当前图已经合格，可直接转到回读。

## 仅在允许后处理时合成或排字

```sh
python labels.py source.png model_clean.png plan.json preview
```

第二张图是已对齐的模型返回图。各框按上述动作处理。输出 `preview/labeled.png` 和 `preview/layout.json`。即使模型改动了其他区域，这些框外的像素均来自原图。三项设置可以限制框内改动。

1. `"erase_mask":"patch.png"` 仅允许从模型图取白色区域的像素。白色区域必须落在授权框内。去字时覆盖旧字和阴影，直接采用模型改字时还需覆盖新字。省略时取完整框。新排文字笔画可以落在授权框中原来没有字的区域。
2. `"preserve_mask":"locked.png"` 的白色像素始终保留原图，用于穿过文字框的箭头、轴线和细节。保护优先于清除和新笔画。两种掩膜都应是与原图同尺寸的二值灰度图，像素值只用 0 和 255，路径相对 plan.json。另有 protected 矩形列表，不能与任何编辑框重叠。
3. 排字避让可在根部设 `guard_px`，即新笔画与保护掩膜之间的留白，默认 1，范围 0 至 8。单项 `max_move` 设允许在框内微移的最大像素数，默认 0，最多 48。先在原字号尝试最小位移，遇到分隔线可调 `gap_px` 增加行间距。找不到空位时整组同步缩小，到达最小字号后仍不行则停止。不要把笔画裁断来让路。

排字 style 使用可用字体的绝对路径和像素字号。若规则给的是点数，按实际 DPI 换算。需要分语言配字时在 style 里增加 zh_font、en_font 或字体集合的 zh_index、en_index。`align` 可选 left、center、right。`keep_together` 保护准确子串不拆行。`min_delta` 可设 1 至 255 的最低逐行峰值通道差，用于排除不可见文字。仍需放大查看每个字符。任一字体缺字时换用符合要求的字体。工具不解析公式源码，不生成掩膜，不自动识别标签。

## 把成图与实读逐项比对

```sh
python labels.py inspect source.png preview/labeled.png plan.json checked_crops
python labels.py review checked_crops/inspect.json observed.json --image preview/labeled.png --report reviewed.json
```

使用模型直接成图时，把第二条命令中的输入换为第一轮的 `proof/inspect.json` 和真实 `candidate.png`。观察表以 id 为键，值为独立读到的字符串数组，按要求的语言次序。仅复原纯排版换行，不折叠有效空格。删除并确实读空时填 `[]`。无法判断时标记待查。禁止用程序从目标或 layout.json 生成观察值。

若实读不一致、文件被替换、未处理区域发生变化、重复键或报告已存在，停止写入报告。`reviewed.json` 只提供转录比对结果。按真实任务补充图形、用字与版式检查后再整理为交付的核对文件。`contract.py` 可检查索引、路径和校对摘要，复杂约定另行核对。
