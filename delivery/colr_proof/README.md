# colr_proof

COLRv1 TrueType 字形 → 独立静态 SVG 校样入口。

完整契约、API、CLI、错误码与验证结果见交付目录根的
[`../COLR_PROOF.md`](../COLR_PROOF.md)。

快速使用：

```python
from colr_proof import render_proof
svg = render_proof("font.ttf", "GRID", 0, (0, 0, 1280, 1280))
```

命令行：

```bash
cd /workspace/delivery
python3 -m colr_proof font.ttf GRID 0 0,0,1280,1280 -o grid.svg
```
