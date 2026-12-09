# colr_proof — COLRv1 TrueType 字形 → 独立静态 SVG 校样入口

字标/印刷底纹团队用它把一份 **COLRv1 TrueType** 字体中的指定彩色字形，按选定
CPAL 调色板和设计单位矩形视窗，导出为**可独立打开的静态矢量 SVG**。

它不是把 `fontTools.pens.svgPathPen.SVGPathPen` 直接画一遍字形轮廓（那条路径
只产出一条默认黑色普通轮廓，完全不解释 COLR 绘制树），而是自行严格解析 COLR
绘制记录，按 COLRv1 的图层/填充/裁剪/变换/引用语义生成 SVG。

* 交付包：`/workspace/delivery/colr_proof/`
* 测试与夹具：`/workspace/delivery/tests/test_colr_proof.py`、
  `/workspace/delivery/tests/colr_fixtures.py`
* 顶层便捷脚本：`/workspace/colr_proof.py`（从 `/workspace` 任意目录调用）
* 依赖：仅使用环境中已有的 FontTools（优先 `/workspace/deps` 的 4.69.1，
  其次 `/workspace/Lib` 的 4.60.1）；包内引导会自动把这些路径加入
  `sys.path`，无需 pip 安装。COLR 字节解析不依赖 FontTools 的 COLR 反编译，
  因此截断/越界可以被精确分类。

---

## 1. Python 入口

```python
from colr_proof import render_proof

svg = render_proof(
    font_path="/path/to/font.ttf",   # 本地 TrueType（静态单字面，含 COLRv1）
    glyph_name="GRID",               # COLRv1 基字形名（字体 glyph order 中的名字）
    palette_index=0,                 # 从零开始的 CPAL 调色板编号
    viewport=(0, 0, 1280, 1280),     # 视窗矩形，字体设计单位，Y 向上：(x0,y0,x1,y1)
)
with open("grid.svg", "w", encoding="utf-8") as f:
    f.write(svg)
```

* 返回值是完整 SVG 文档字符串（UTF-8），以 `<svg xmlns=...>` 开头、`</svg>`
  结尾，可直接保存或交给浏览器/渲染器打开。
* 视窗约定为**角点** `(x_min, y_min, x_max, y_max)`（设计坐标 Y 向上）；
  必须满足 `x1 > x0`、`y1 > y0`。需要 `(x, y, width, height)` 时传
  `viewport_xywh=True`，或用 `colr_proof.parse_viewport(..., xywh=True)`。
  视窗也接受逗号字符串 `"0,0,1280,1280"`。
* SVG 根为 `viewBox="x0 -y1 w h" width="w" height="h"`，内部用
  `matrix(1 0 0 -1 0 0)` 把字体 Y-up 坐标翻成 SVG Y-down；视窗外内容由
  viewBox 裁掉，未绘制区域完全透明（不铺背景）。
* 不抛异常的结果对象版本：

  ```python
  from colr_proof import render_proof_result
  result = render_proof_result("font.ttf", "GRID", 0, (0, 0, 1280, 1280))
  if result["ok"]:
      svg = result["svg"]
  else:
      print(result["error"]["code"], result["error"]["table"],
            result["error"]["reference"], result["error"]["message"])
  ```

便捷别名：`render_colr_proof`、`render_colr_svg`、`proof_glyph`、
`colr_glyph_to_svg`、`render`、`export_colr_svg`、`colr_proof_glyph`；
写文件用 `render_proof_to_file(..., out_path)`（先完整渲染并通过 XML
良构检查，成功后才写盘，失败不留半截文件）。

从 `/workspace/delivery` 之外使用时：

```python
import sys
sys.path.insert(0, "/workspace/delivery")
from colr_proof import render_proof
```

或直接运行顶层脚本 `/workspace/colr_proof.py`（它会自行挂载 delivery 目录）。

## 2. 命令行

```bash
cd /workspace/delivery
python3 -m colr_proof FONT.ttf GLYPH PALETTE "x0,y0,x1,y1" [-o out.svg] [--xywh]
```

示例（128×128 印刷底纹，1280×1280 视窗，第 0 套配色，输出到 stdout）：

```bash
python3 -m colr_proof texture.ttf GRID 0 0,0,1280,1280 > grid.svg
```

写到文件：

```bash
python3 -m colr_proof logo.ttf EMBLEM 1 0,0,16,16 -o emblem_palette1.svg
```

成功时 SVG 写到 stdout（或 `-o` 文件），退出码 0。失败时 stderr 输出**一行
JSON**，例如：

```json
{"ok": false, "error": {"code": "COLR_GLYPH_CYCLE", "type": "ColrGlyphCycleError",
 "table": "COLR", "message": "PaintColrGlyph sub-glyph reference cycle detected: gid 1 -> gid 2 -> gid 1",
 "reference": "PaintColrGlyph cycle: 1 -> 2 -> 1", "offset": null}}
```

| 失败类别 | 异常类型 | `code` | CLI 退出码 |
|---|---|---|---|
| 字体打不开/无 COLR 表 | `FontOpenError` | `FONT_OPEN_FAILED` | 10 |
| 字形名不存在/无 BaseGlyph 记录 | `GlyphNotFoundError` | `GLYPH_NOT_FOUND` | 11 |
| 调色板编号越界/无 CPAL | `PaletteIndexError` | `PALETTE_INDEX_OUT_OF_RANGE` | 12 |
| 超出支持范围（v0、ClipList、可变 Paint、未知格式等） | `UnsupportedColrError` | `UNSUPPORTED_COLR` | 13 |
| COLR 绘制记录被截断 | `ColrTruncatedError` | `COLR_TRUNCATED` | 20 |
| 图层切片超出 LayerList 范围 | `ColrLayerRangeError` | `COLR_LAYER_RANGE` | 21 |
| 偏移/引用超出表或数组范围 | `ColrReferenceOutOfRangeError` | `COLR_REFERENCE_OUT_OF_RANGE` | 22 |
| 子字形（PaintColrGlyph）引用成环 | `ColrGlyphCycleError` | `COLR_GLYPH_CYCLE` | 23 |
| Paint 偏移图成环（畸形） | `ColrPaintCycleError` | `COLR_PAINT_CYCLE` | 24 |
| 记录违反输入契约（如渐变三点共线、奇异矩阵） | `ColrMalformedError` | `COLR_MALFORMED` | 25 |

所有异常都是 `ColrProofError` 子类，带稳定 `code`、`table`（通常 `COLR`，
调色板/轮廓问题为 `CPAL`/`glyf`）、可定位的 `reference`（如
`BaseGlyphList[3].paintOffset=...`、`LayerList[12].paintOffset`、
`PaintColrLayers@0x..(firstLayerIndex=..,numLayers=..) -> LayerList(LayerCount=..)`、
`PaintColrGlyph@0x..Glyph=..`）和可选 `offset`。

**失败时绝不返回残缺 SVG**：整棵树先解析/校验、SVG 先在内存中完整生成并通过
`ElementTree` 良构解析，之后才返回/写盘。入口无跨调用可变状态（每次调用都新建
解析器、写入器与字体对象并关闭），同一进程中某次失败后，随后对合法字体的调用
照常成功（`tests/test_colr_proof.py::ErrorClassificationTests` 专门覆盖）。

## 3. 支持的 COLRv1 方言与渲染保真

本环境 FontTools 实现的是当前 OpenType COLR 修订方言，Paint 格式编号与早期
草案不同，本入口按**实际字节规范**解析（已用环境内 FontTools 生成的字体逐字节
核对偏移基准）：

| format | 表 | 处理 |
|---:|---|---|
| 1 | `PaintColrLayers`：`u8 numLayers` + `u32 firstLayerIndex`，切片全局 `LayerList` | 按切片顺序作为从底到顶的图层 |
| 2 | `PaintSolid`：`u16 paletteIndex` + `F2DOT14 alpha` | `fill` + `fill-opacity`（CPAL alpha 与 COLR alpha 相乘） |
| 4 | `PaintLinearGradient`：`Offset24 ColorLine` + **六个 FWORD 参考点** `p0=(x0,y0), p1=(x1,y1), p2=(x2,y2)` | 三点渐变，见下 |
| 10 | `PaintGlyph`：`Offset24 child` + `u16 glyphID` | 字形轮廓 → `<clipPath>`，子树裁剪其中（支持嵌套轮廓裁剪） |
| 11 | `PaintColrGlyph`：`u16 baseGlyphID` | 引用另一 BaseGlyph 的整棵绘制树，defs 片段 + `<use>` |
| 12 | `PaintTransform`：子 Paint Offset24 + `Offset24 Affine2x3`（6 个 Fixed：`xx,yx,xy,yy,dx,dy`） | `<g transform="matrix(xx yx xy yy dx dy)">` |
| 14 | `PaintTranslate`：子 Paint Offset24 + `FWORD dx,dy` | `<g transform="translate(dx dy)">` |

ColorLine：`u8 Extend`（仅支持 PAD=0；REPEAT/REFLECT 明确报
`UNSUPPORTED_COLR`）、`u16 StopCount`、每停靠点 `F2DOT14 StopOffset` +
`u16 PaletteIndex` + `F2DOT14 Alpha`。按题设输入保证：停靠位置 0→1 严格递增、
首末为 0/1、三点不共线。`paletteIndex == 0xFFFF`（前景色索引）一律按
**不透明黑色** `#000000` 处理，记录自身 alpha 仍生效。

偏移基准（解析器全部做边界检查）：COLR 头内偏移相对 COLR 表起点；
`BaseGlyphPaintRecord.paintOffset` 相对 **BaseGlyphList 起点**；
`LayerList.Paint[i]` 偏移相对 **LayerList 起点**；Paint 内 Offset24
（子 Paint、ColorLine、Affine2x3）相对**该 Paint 表起点**。

### 三点线性渐变的等价 SVG 映射

COLR 修订规范中，停靠 0 对齐 `p0`、停靠 1 对齐 `p1`，颜色沿 `p0p1` 插值，
并沿平行于旋转向量 `r = p2 - p0` 的方向投影。令 `v = p1 - p0`，把 `v`
正交投影到垂直于 `r` 的方向得到 `w = v - proj_r(v)`，令 `p3 = p0 + w`；
则该三点渐变与“沿 `p0→p3` 的普通 SVG `userSpaceOnUse` 线性渐变（垂直投影）”
的参数 `t` 完全一致。导出器据此生成普通 `<linearGradient>`（PAD 对应 SVG
默认 `spreadMethod="pad"`），因此渐变方向、颜色、透明度与规范一致；变换祖先
会像规范注释所说那样等价于变换三个参考点（嵌套 group/use 的坐标空间自然保证）。

### 裁剪、变换与复用

* 每个 `PaintGlyph` 生成一个按 glyph ID 去重的 `<clipPath>`（轮廓由 FontTools
  pen 从**原始 glyf 表**提取，简单轮廓与 TrueType 复合轮廓都会把组件变换
  分解进同一条 `d`，坐标即 COLR 使用的设计坐标，不受 hmtx lsb 对齐偏移影响）。
  其 child 子树包在 `<g clip-path=url(#cpN)>` 中；嵌套 `PaintGlyph` 形成
  嵌套裁剪。
* 实色/渐变叶子在当前裁剪链内绘制覆盖矩形：矩形范围由各活跃裁剪轮廓边界经
  CTM 映射、再逆映射到叶子空间求得，避免固定超大几何；裁剪外不可见。
* `PaintColrGlyph` 目标（以及结构完全相同且重复出现的复合子树）只在
  `<defs>` 中生成一次片段，站点用 `<use href=... xlink:href=...>` 实例化。
  每个引用点保留自己的变换包裹与祖先裁剪，所以**同一子字形在两个位置以不同
  变换引用时两处都显示，并分别受所在位置裁剪约束**（有专门像素测试）。
* 图层顺序严格按 COLR 切片/子节点顺序（后绘制者在上）。

### 128×128 印刷底纹与 128 KiB 限制

`tests/colr_fixtures.py::build_texture_font` 按题述构造代表字体：一枚
8×8 设计单位、两层颜色（红色外框方块 + 内部 4×4 红→蓝三点渐变方块）的徽记；
`ROW` 用 128 个 `translate(c*10,0) → PaintColrGlyph(EMBLEM)` 排一行，
`GRID` 用 128 个 `translate(0,r*10) → PaintColrGlyph(ROW)` 排 128 行；
相邻原点间隔 10，视窗 `(0,0,1280,1280)`。

实测（本环境）：

* 导出 SVG **19,184 字节**（未压缩，上限 131,072 字节，约为上限的 15%），
  完整矢量，含 256 个 `<use>`（GRID 体 128 个 `bg4`(ROW) + ROW 片段内
  128 个 `bg3`(EMBLEM)），嵌套实例化出全部 128×128 = 16,384 枚徽记。
* 用系统 librsvg（ctypes 离屏渲染）与独立的 resvg（@resvg/resvg-js）双渲染器
  做像素核查：16,384 个徽记外层红色采样点全部命中；每列/每行 32,768 个间隙
  采样点 alpha 全为 0；不透明像素总数恰为 16,384×64（每枚 8×8）；切换到
  第 2 套 CPAL 后 16,384 个采样点全部变为调色板 1 的绿色。
* 放大 4×4 局部目视确认两层颜色、水平渐变方向与透明间隙。

> 说明：resvg 在“40×40 小视窗却仍包含全量 1280 树”的手工放大裁剪文件上会
> 触发其自身 `geom.rs` 的 panic（与 SVG 合法性无关，librsvg 正常；任务要求的
> 1280 视窗文件在 librsvg 与 resvg 下均通过全部像素核查）。导出器按视窗
> viewBox 裁剪，不删减树，以保证指定视窗内所有内容完整。

## 4. 测试

```bash
cd /workspace/delivery
python3 -m unittest tests.test_colr_proof -v
```

18 个用例覆盖：SVG/XML 契约、viewBox/透明、两套 CPAL、alpha 与三点渐变
几何、复合轮廓、视窗解析、128×128 体积与结构、librsvg 像素级全徽记/间隙核查、
双站点共享子字形+异变换+异裁剪（含像素）、三类失败的异常类型/码/引用、
无 COLR 表、同进程失败后恢复、CLI 成功/JSON 错误/退出码/`-o` 原子性。
含 librsvg 的像素用例在缺库时自动 skip。

## 5. 代码布局

```
delivery/colr_proof/
  __init__.py        公共 API 与异常导出
  __main__.py        python3 -m colr_proof CLI（JSON 错误 + 区分退出码）
  _bootstrap.py      FontTools 路径兜底（/workspace/deps、/workspace/Lib）
  errors.py          ColrProofError 体系与退出码
  colr_reader.py     严格边界检查的 COLR 原始字节解析器 + 循环/越界分类
  palette.py         CPAL 选择、颜色/alpha、0xFFFF 前景→不透明黑
  outline.py        原始 glyf 轮廓提取（简单/复合）与边界
  svg_writer.py      树→紧凑 SVG：三点渐变正交化、裁剪、CTM 覆盖矩形、
                     defs/use 结构去重复用
  api.py             render_proof / render_proof_result / render_proof_to_file
delivery/tests/
  colr_fixtures.py   题述纹理/双裁剪/复合/畸形 COLR 夹具工厂
  _svg_pixels.py     librsvg+cairo 像素探针（可选）
  test_colr_proof.py
/workspace/colr_proof.py   顶层便捷 shim
```
