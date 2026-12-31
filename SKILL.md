---
name: rocket-fluent-poly
description: 使用 ANSYS Fluent Meshing 的 Watertight Geometry 流程，为火箭、飞行器及风洞外流场创建或迭代非结构多面体网格。适用于多舵角批处理、局部改模与喷管内封、棱柱边界层、近场和喷流圆柱体加密、栅格舵及支杆几何保真、Fluent 双重回读、三维表面与真实体网格切面的离线 HTML 交付。纯 ICEM 分块全六面体任务另选结构网格技能。
---

# 火箭外流场非结构多面体网格

以用户指定的 CAD 版本和实际求解边界为准。主成果是 Fluent 可回读的 `.msh.h5`，检查页使用同一文件的原始多边形与真实体网格截线。若只要求复查、预览或局部迭代，从相应步骤开始，保留已确认的其他设置。

## 按任务选入口

- 首次划分或改几何，先读[几何与局部保真](references/geometry.md)，再按[Fluent 分阶段划分](references/meshing.md)准备配置、执行日志并检查各阶段。
- 复用定稿、批量偏转栅格舵、喷管封堵位置改变或恢复中断任务时，读[多工况迭代与共节点内腔](references/iteration.md)。优先从实际定稿总览、检查页和当前 CAD 恢复配置。先验证基准工况，再展开其余工况。
- 已有体网格或正在排查低质量单元，读[回读与实测](references/quality.md)。先分清 Fluent Meshing 原始单位、求解器单位和显示单位。
- 生成或验收检查页，读[交互预览](references/preview.md)。按实测坐标为关键局部设置三维视角及剖面。
- 交付时保留用户指定格式。未要求启动计算、发布数据、清理文件或关机时，不附带执行这些操作。

## 划分与迭代

1. 记录输入路径与版本、坐标单位、长轴与喷流方向、外域六个边界、每个入口和壁面的物理含义。确认流体区数、孔隙和连通性。用户指定光顺圆柱或直接相交时在几何阶段处理，保留其余真实锐边、孔口与外形。比较的是经过认可的 CAD 和最终网格。
2. 区分显式要求、旧版沿用值与本次假设。配置模板 [example.json](assets/example.json) 采用合成尺寸和名称，适用于 +X 同轴三圆柱、单一外流体和一个排除区。它不会自动生成 CAD 或判断喷口位置。模型不符时先改拓扑与配置。Fluent 版本差异通过小规模试划和任务回显核对。
3. 预算要计入重叠加密、棱柱、细小特征和尺寸过渡。先试划、测峰值内存和每百万单元成本，再逐步增加并行度。留出操作系统、导出和回读余量，避免同时跑多个大内存阶段。接近上限先检查无效加密、重复细化与远场过渡，不能擅改用户指定首层高度或受保护的几何。
4. 依次检查 BOI、面网格、区域、边界层作用域和多面体填充。按空间位置定位坏单元。局部优化优先约束壁面、锐边和首层，保留上一个能回读的版本。每次改变几何、体网格坐标或拓扑后重新做相关验证。不要把修改 HDF5 私有设置或直接改连接关系作为默认路径。
5. 用最终文件重开独立 Meshing 和求解器进程。核对米制包围盒、边界类型、最小体积、最低和平均正交质量、直方图、翘曲、实际首层厚度和逐层可追踪面积。区分粒子跟踪子剖分警告和原始体单元异常。保留未解决的警告与位置，缺测值写明缺测。
6. 预览页必须支持**双击确定旋转中心**，选点时保持画面不跳动。按需求检查支杆台阶旧址、格壁交线、喷口和三重加密接续位置。远场与模型尺寸相差很大时，默认隐藏远场。用真实浏览器验证可见面拾取、旋转、隐藏分组、缩放、剖面切换和还原。
7. 若要求先预览再定稿，先交付检查页，等待确认。定稿前复核预览所用网格的 SHA-256，与交付文件逐字节对应。需要修改网格时重做检查和预览。默认只交付 Fluent 网格和离线 HTML，多个工况加一个相对链接总览。把复用参数、几何与质量统计、验收提示及校验值写进检查页或总览。按用户指定范围清理，先核实原始输入和保留集，再逐项删除。未经要求不生成 Pointwise 或 CGNS 副本。

## 工具约定

以下示例在**项目工作目录**运行，`$S` 指向本技能目录。用独立的新目录记录每个方案，避免覆盖旧成果。计划生成仅用标准库。完整后处理使用 Python 3.11+、NumPy 和 h5py。优先复用当前项目环境或用户目录 `.codex/venvs/rocket-fluent-poly` 下已有的隔离环境。在缺少依赖的环境中可用 `python -m pip install -r "$S/requirements.txt"` 安装。Fluent 内嵌 Python 与后处理 Python 各自运行。

```powershell
$S = Join-Path $HOME '.codex/skills/rocket-fluent-poly'
if (-not (Test-Path -LiteralPath ./case.json)) {
    Copy-Item -LiteralPath "$S/assets/example.json" -Destination ./case.json
}
# 用当前 CAD 的单位、分区和加密体替换样例值，再生成批处理文件。
python "$S/scripts/plan.py" case.json --out RUN
if ($LASTEXITCODE -ne 0) { throw 'Check mesh configuration' }
# 按 references/meshing.md 执行 00 至 50 阶段。检查两个回读日志后再运行下列命令。
$mesh = "RUN/30_poly/poly.msh.h5"
python "$S/scripts/mesh_data.py" $mesh DATA --layers 3 --cut longitudinal,0,0,1,0.00003 --cut transverse,1,0,0,0.25
if ($LASTEXITCODE -ne 0) { throw 'Incomplete mesh extraction' }
python "$S/scripts/verify.py" $mesh DATA RUN/40_readback RUN/50_solver --limit 50000000
if ($LASTEXITCODE -ne 0) { throw 'Resolve readback or quality issues before release' }
# 有精确的 CAD 约束时，按 references/geometry.md 编写 features.json 并运行 features.py。
python "$S/scripts/preview.py" DATA check.html
```

若用户要求先做小样，用单独的试划目录和经过核算的粗网格或局部模型。示例并非低成本小样。小样完成后只展示其结果，等待用户指定下一步。

将示例的层数、切面位置和上限改为本次实际要求。截面偏置使用**米**，几何特征参数使用**毫米**。工具不会替用户完成不具备条件的 CAD 导入或本机 Fluent 作业。缺少许可或环境时明确指出已生成的输入、已测项目和未执行的阶段。
