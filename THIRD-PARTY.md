# 第三方组件

- 默认模型衍生自 Stephan Sturges / Aircortex 的 WALDO，基于 YOLOv8l-p2 迁移学习。模型集合还包括从 Ultralytics 官方权重迁移训练的版本。[WALDO 项目及其许可说明](https://github.com/stephansturges/WALDO)
- Ultralytics YOLO 使用 AGPL-3.0 或其商业许可。随附的 AGPL-3.0 文本位于 licenses 中。发布者应根据使用的许可履行相应的源码提供义务。[Ultralytics 许可](https://www.ultralytics.com/license)
- 其余依赖含 PyTorch、TorchVision、SAHI、Rasterio、GDAL、ezdxf、NumPy、SciPy、Pillow 和 Python。离线运行环境内保留了安装包附带的许可证。源码版通过用户自己的 Python 环境安装依赖。
- 原生 DWG 转换调用本机安装的 Autodesk AutoCAD。用户自行提供有权使用的安装环境。
