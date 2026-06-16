参考图与平台 profile（v2.9.0）

本目录按平台分子文件夹，与仓库 references/ 同步。

  mtk/       — MTK / VIVO Y51（720×1570），详见 mtk/readme.txt
  qualcomm/  — Qualcomm（1080×2364），详见 qualcomm/readme.txt

标定命令（在仓库根目录）：
  py -3 calibrate_mtk.py --regenerate-roi
  py -3 calibrate_qualcomm.py --regenerate-roi

批量回归：
  py -3 _run_mtk_batch.py
  py -3 _run_qual_batch.py
