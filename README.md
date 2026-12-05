# Pole Studio · 杆位工作台

Windows 本地桌面工具，用于从带地理坐标的无人机正射影像中识别配电杆位。支持单模型和双模型识别、同项目拼图复核、草稿和审核版本、按坐标导出 CAD、从完整审核图中留出独立验证图，以及用新审核数据微调模型。工作台使用本地文件，首次打开时项目列表为空。

## 使用 Windows 离线版

将完整压缩包解压到一个长期保留且可写的文件夹，双击 Start.cmd。识别和训练使用 NVIDIA CUDA。此版本的训练配置为 1024 像素输入、每批 2 张，适用于兼容 CUDA 12.8 的 NVIDIA 驱动和 8 GB 级显存。需要原生 DWG 时，在「设置与备份」中指定本机已安装的 AutoCAD 核心控制台 accoreconsole.exe。

1. 在「项目与图幅」导入自己的台区文件夹。GeoTIFF 或 TIFF 加同名 TFW、PRJ 应使用以米为单位的投影坐标系。
2. 选择图幅并识别。初次识别和训练都使用 models/default.pt。其他模型在「训练与模型」中可供比较和选择。此前工程的验证成绩不会随模型导入。
3. 在拼接复核图上修改杆位，逐幅点击「完成本幅审核」。黄线可以按原坐标导出，红线用于临时标记。杆位原生 DWG 出图需要本项目含相应底图参照的 DWG 或 DXF。
4. 首次训练可选两幅或更多完成审核且地理范围互不重叠的图幅，其中至少一幅可留出验证且包含杆位。也可在设置中指定独立固定验证影像及参考点 CSV（表头 E,N，单位米）。训练支持约 4 cm 或 5 cm 的正方形像素。模型权重、切片缓存和任务日志写入本机工作数据目录。
5. 可在「设置与备份」执行合成影像自检。它使用默认模型实际识别和训练一轮，在系统临时目录写入测试结果。自检用于验证工作流程，工程精度需要用自己的独立图验证。

默认工作数据在 app/工作数据。也可以在启动前设置环境变量 POLE_STUDIO_DATA 指向独立目录。开始使用后请保留安装和影像路径，工作数据库以绝对路径引用文件。

## 从 GitHub 源码运行

在 Windows 安装含 Tcl/Tk 的 64 位 Python 3.13 和 NVIDIA 驱动。在仓库目录运行以下 PowerShell 命令，从包索引安装依赖。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/cu128
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
New-Item -ItemType Directory -Force models
```

将发布者提供的 default.pt 放到 models 目录。需要比较其他模型时，也将 model_*.pt 放入同一目录。双击 Start.cmd 即可运行。只加载来自可信发布者的 PyTorch 权重。无须 Codex、付费云服务或原项目目录。

## 发布者

将源码包解压后作为仓库内容提交，将 models/default.pt 和需要公开的其他 .pt 分别作为 GitHub Release 附件。下载源码版的用户可以只取默认模型。依赖由公开包索引安装。公开仓库不需要离线 Python 环境、工作库或任务文件。第三方授权和来源见 THIRD-PARTY.md。

若要通过 GitHub Release 提供完整 Windows 离线版，大压缩包可按以下方式拆分。发布者在包含离线 ZIP 的文件夹执行下面第一行，再把 ReleaseParts 中所有分卷和 parts.json 作为同一 Release 的附件。下载者将附件放在同一个目录，从源码取 release_parts.py，执行第二行即可校验并还原完整 ZIP。源码加单独模型权重的发布方式也可独立使用。

```powershell
.\PoleStudio-Portable\runtime\python.exe .\PoleStudio-Portable\release_parts.py split .\PoleStudio-Windows.zip .\ReleaseParts
py -3 .\release_parts.py join .\ReleaseParts .\PoleStudio-Windows.zip
```
