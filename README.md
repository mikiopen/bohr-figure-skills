# 科研图稿修订工具

三套可单独使用的 Skill，分别处理科学关系、历史版本与图中文字。每一个目录都包括操作说明、辅助脚本、验证范围和局限。输入图稿、编辑模型和字体由运行环境提供。

| 要解决的问题 | 使用说明 | 复核重点 |
| --- | --- | --- |
| G02 关系图的箭头校正与重排 | [使用流程](repair-diagram-arrows/SKILL.md) · [参数与示例](repair-diagram-arrows/TOOLS.md) | 逐边检查汇聚与分叉，采样真实箭头轮廓，避开文字和保留线 |
| G03 局部修改与连续版本保护 | [protect-figure-revisions](protect-figure-revisions/SKILL.md) | 锁定指定父版，核对蒙版内外的实际像素和跨版本对照 |
| G04 文字修正与中英双语排版 | [使用流程](correct-figure-labels/SKILL.md) · [参数与示例](correct-figure-labels/TOOLS.md) | 对比成图裁片，保护框内细线，分语言排字及核对符号和精度 |

v3.0.0 更新 G02、G04 及说明。G03 沿用 v2.0.0 的文件。各版本可通过对应的 Git 标签查看。

## 使用方法

1. 进入对应目录，阅读 `SKILL.md`。向能够处理图像的 AI 提供原图、经过确认的修改要求，以及关系表、版本表或术语表。所有路径换成当前环境的真实路径。
2. 先确认模型编辑、允许修改的部位及后处理权限。在竞赛环境中，使用题目指定的模型进行实际图像编辑。脚本可用于辅助和检查，不能替代必须进行的模型编辑。
3. 将工作文件留在独立目录。每次从成品重新读图，按实际要求交付。每个目录的 `SUBMISSION.md` 列出已验证的范围和需要视觉判断的环节。

## 本地环境

需要 Python 3.10 或更新版本。像素处理使用 Pillow 9.2 或更新版本。图关系转录检查仅依赖标准库。对内嵌 JSON Schema 的额外验证可选用 jsonschema 4。字体必须覆盖图稿所需字符。

在仓库根目录可以查看各脚本的参数。

```sh
python repair-diagram-arrows/edge_pass.py --help
python protect-figure-revisions/revision.py --help
python correct-figure-labels/labels.py --help
```

图像检查中的计数、文件摘要和几何测量各自只能验证部分条件。特别是箭头方向、替换物身份和文字回读，仍要对照实际图稿。请保留原件，并且仅处理有权使用的材料。
