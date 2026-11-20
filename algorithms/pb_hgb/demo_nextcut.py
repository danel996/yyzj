# -*- coding: utf-8 -*-
# 用法：python demo_nextcut.py 40109总推进距离矿压数据集.xlsx
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from algorithms.pb_hgb import zhijia_nextcut as zn

path = sys.argv[1] if len(sys.argv) > 1 else '40109总推进距离矿压数据集.xlsx'
pos, ylen, M = zn.load_xlsx(path)
print('刀数×支架数：', M.shape, '  推进距离：', pos[0], '～', round(pos[-1], 3), 'm')

table = zn.predict_next(pos, ylen, M)
print(table.head().to_string(index=False))
table.to_excel('下一刀预测.xlsx', index=False)
print('已保存：下一刀预测.xlsx')

tab, _ = zn.backtest(M, pos)
print(tab.to_string(index=False))
