# 关系与像素核对工具

各命令从脚本目录演示。评测时把脚本名换成 `/skills/weekly-skill/` 下的完整路径，数据和新目录都放在 `/app/work`。Python 3.10+。关系检查只用标准库，读写图片需要 Pillow 9.2+。仅使用环境已提供并允许的工具。

## 独立比对

先把权威关系写成 `reference.json`。示例中的名称和坐标仅演示格式。

```json
{"nodes":[{"id":"a","label":"Input"},{"id":"b","label":"Output"}],
 "edges":[{"from":"a","to":"b","kind":"flow","line":"solid","marks":["none","arrow"]}],
 "layout":"portrait","order":[["a","above","b"]],"tolerance":5}
```

从实际候选图另行读出 `observed.json`，包括多余的边。这里展示与上图关系相符时可能的实读格式。

```json
{"size":[200,320],"nodes":[{"id":"a","label":"Input","box":[40,20,160,80]},{"id":"b","label":"Output","box":[40,230,160,290]}],
 "edges":[{"from":"a","to":"b","kind":"flow","line":"solid","marks":["none","arrow"],"points":[[100,80],[100,230]],"width":3,"head_px":12,"color":"#23394B"}]}
```

```sh
python check_graph.py reference.json observed.json audit.json
python edge_pass.py inspect candidate.png observed.json endpoint_crops
```

- 像素从左上角计，`size` 为宽、高。`box` 是左、上、右、下。沿观察到的路径顺序列 `points`，弧线可密集取点。`marks` 依次给两端的实际形状，使用 none、arrow、bar 或 unknown。普通流向为 flow，促进用 activate，抑制用 inhibit。只有 undirected 和 bidirectional 忽略路径顺序。`line` 记录实虚等线型，前后用相同字典。关系或边注不同的平行线分别记录。
- 参考中 `layout` 可为 portrait、landscape、square、any。`order` 支持 above 和 left。要求固定尺寸时才附 `size`。`tolerance` 为端点离框容差，`port_gap` 为近邻落点告警距离。每条边可有 `label`。观测另可给 `labels` 列表，每项带 text 与 box。需要所有边注定位时，在参考中设 `check_label_boxes` 为 true。
- `audit.json` 中 issues 为转录不符，退出码 2。检查 degrees 和 inspect，逐个复查共用线段、触碰、交叉、贴近的端点。几何告警仍需视觉判定。
- `inspect` 在新目录生成每条边起止端的三倍裁片和 `pixel_check.json`。对简单实线，按成图取样填写线色、线宽与箭头长度或横杠尺度。工具沿路径寻找颜色断点，在两端比较端部、前段、箭翼和线身的连续宽度。`inspect_edges` 指出需重点复查的边。可用 `color_slack` 调整每个 RGB 通道的容差，默认 75。小于 8 像素的尖端、细小虚线、空心尖端、复杂背景和颜色相近的框线无法可靠识别。字段不足时仅看裁片。工具不会自动找出没被转录的线。

## 受限补线

只在案例允许后处理、模型确实完成底图编辑且原图适合不透明单色实线时使用。先检查旧尖端已擦干净。根据返回底图实际位置另存 `plan.json`，不能沿用重排前坐标。

```json
{"size":[200,320],"axis":"vertical","route":"avoid","allow_strokes":true,
 "nodes":[{"id":"a","label":"Input","box":[40,20,160,80]},{"id":"b","label":"Output","box":[40,230,160,290]}],
 "edges":[{"from":"a","to":"b","kind":"flow","line":"solid","marks":["none","arrow"],"width":3,"head_px":12,"color":"#23394B"}],
 "protected":[[0,0,15,300]]}
```

```sh
python edge_pass.py finish model_plate.png plan.json attempt_1 --reference reference.json
```

1. 参考和计划里的每条边均需有明确 marks。原有正确线填实测 points 和 `"draw":false`，避免重描。手动折线及自环给全路径 points。未给 points 时，按对端次序分配端口，避开保留线落点。把图例、禁改区、文字加入 protected 矩形列表或 labels 注释框。
2. axis 选 vertical 或 horizontal。`"route":"avoid"` 会优先走通畅的同轴直线，受阻时按线长及转弯代价寻找直角通道，绕开节点、保护区、注释和保留线。clearance 默认为 4 像素额外留白。反馈边可用 `"faces":["r","r"]` 指定起止侧，t、b、l、r 分别是上、下、左、右。需要斜直线时改用 direct 并检查是否穿框。非矩形对象量取轮廓落点后手填路径。
3. 发生冲突时停止，调整通道或返回模型局部修复。密集图可能有可行路线而自动规划未找到。虚线、渐变、复杂符号交给模型。成功后检查 `attempt_1/candidate.png`。`plan_check.json` 和 `planned_paths.json` 仅说明计划，实际交付前必须重新读图，逐边复查。

`contract.py` 负责结果索引和路径检查，可选 jsonschema 4 校验简单内嵌结构。复杂引用或额外要求按案例另核。
