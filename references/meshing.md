# Fluent Meshing 2022 R1 多面体划分

本流程从封闭的外流场 CAD 或可恢复的导入检查点开始，使用 Fluent Meshing 的 Watertight Geometry 工作流。生成器只写批处理输入。正式划分需要本机具备相应许可的 Fluent、CAD 导入组件和足够的内存、磁盘空间。

## 先确定几何与分区

1. 根据实际 CAD 确认箭轴、尾端位置、箭体直径、喷流方向和坐标单位。模板采用毫米、沿 +X 的同轴圆柱。若模型坐标系不同，先统一坐标系，再填写参数。所有示例名称和尺寸均为演示值。
2. 准备一个长方体外域，扣除封闭箭体，保留独立内壁。入口使用封闭截面。流程针对“外部流体 + 一个待排除内腔”这两个初始区域。若有多个内腔、开放边界、不同流体或固体共轭传热，先调整几何与区域步骤。
3. 在同一 CAD 文件内另外创建三个闭合圆柱体，分别覆盖喷流核心、箭体近场和较长的尾流。它们是独立的 Body of Influence（BOI）。允许空间重叠。保持体之间独立，不布尔切割、不共享拓扑、不压印到流体体上。每个圆柱要有独立的体标签，并将其全部面归入一个独立的面选择集。
4. 给六个远场面、箭体壁面和各入口分别命名。示例远场面导入时为 wall，入口原类型由配置指定。确认所有真实壁面均已列入棱柱层作用范围。没有喷流入口时将 `inlet_labels` 设为空数组，同时删除只作用于入口的局部尺寸项。

配置中的 `bounds_mm`、`start_mm`、`length_mm`、`radius_mm` 用于核查几何和估算预算。**改变这些字段不会自动移动 CAD 面。** 调整圆柱尺寸时，应同时修改 CAD 并重新导入。`size_mm` 通过原生 Add Local Sizing 实际传入 Fluent。三重加密区的尺寸由小到大可以设为 2、10、50 mm，具体数值应按模型和预算调整。

## 生成批处理目录

以下命令均从项目工作目录执行，沿用 SKILL.md 中指向技能目录的 `$S`。计划生成器只需 Python 3.9 以上版本的标准库。先把配置复制到项目目录，再依据 CAD 编辑该副本。已有配置时直接检查其内容，避免覆盖。

```powershell
if (-not (Test-Path -LiteralPath ./case.json)) {
    Copy-Item -LiteralPath "$S/assets/example.json" -Destination ./case.json
}
# 编辑 case.json 后执行一次
python "$S/scripts/plan.py" case.json --out RUN
```

输出目录须为空。将准备好的 `domain.scdoc` 放在 `RUN/input/`，文件名应和 `source.file` 对应。目录中还包含 `settings.json`、`budget.json`、嵌入式 Python 文件 `workflow.py` 和六个独立的阶段目录。配置用 ASCII 小写标识符，建议用短的英文工作路径。只使用可信的 CAD、检查点和脚本。

如已有 **Import Geometry 完成后的原生 WTM 检查点**，可把 `source.file` 改为 `imported.msh.h5`，并在 `input/` 放置该文件及其伴随工作流目录。此时导入阶段从检查点读取。检查点必须仍然引用可访问的原始 CAD，且尚未添加尺寸控制。普通三角面网格、求解器导出的文件或缺失工作流状态的 HDF5 文件不适合作为此入口。

### 参数如何映射到 Fluent

| 配置 | 用途和核查方式 |
| --- | --- |
| `bois[].body_label` | 以 Fluent 的 BOI 选择列表为准，常包含导入器自动添加的前缀。核对日志中三个 BOI 的目标尺寸与实际作用面。 |
| `bois[].face_zone` | 导入后覆盖整个圆柱的几何面区名，用于几何检查。它可以与体标签不同。 |
| `boundaries.wall_labels`、`surface.face_sizes`、`surface.curvature` | 命名面标签控制面尺寸、曲率角及最小尺寸。保留细小开口、尖锐特征和窄缝需要与实际几何匹配。 |
| `boundaries.wall_zones` | 创建区域之后的精确壁面区名，包含 Fluent 追加的编号后缀。与实际棱柱作用区逐项比对。 |
| `regions.exterior`、`regions.void` | 填写 Create Regions 生成的原始区域名称。先在区域视图中确认包围箭体的流体区和待剔除的封闭腔。 |
| `layers` | 首层厚度、层数与增长率独立于面网格及体网格增长率。三层示例为 0.2、0.24、0.288 mm，总厚 0.728 mm。 |
| `poly` | 控制远场最大单元长度、增长率、特征角、合并及改善设置。边界平滑关闭，棱柱层附近允许平滑。 |

## 运行顺序与检查点

每阶段使用**独立的 Fluent 进程**，工作目录必须是该阶段目录。按下表顺序执行，每一步完成并检查后再启动下一步。保留 `.msh.h5`、对应的 `*_workflow_files`、原始 CAD、自动生成的 `.trn` 以及整个目录结构。不要把脚本送入系统 Python 直接执行，`workflow` 对象由 Fluent Meshing 提供。

| 目录 | 模式 | 完成后应得到或检查 |
| --- | --- | --- |
| `00_import` | Meshing | `cad.msh.h5`。确认 mm、六个外表面、入口、壁面标签和三个独立 BOI。 |
| `10_surface` | Meshing | `surface.msh.h5`。确认三个 BOI 添加成功，尺寸场已计算，几何仍封闭，各小特征分辨充分。 |
| `20_regions` | Meshing | `regions.msh.h5`。检查表面改善后的最大偏斜度、孔洞、分区、六个压力远场和压力入口。进入体网格前确认两个区域及方向。 |
| `30_poly` | Meshing | `poly.msh.h5`。检查 `PRISM_WALLS`、三个 BOI、尺寸场、棱柱层、改善前后质量和单元数。 |
| `40_readback` | Meshing | 全新进程读取保存的体网格，输出质量极限、质量分布、网格检查、边界和规模。 |
| `50_solver` | Solver | 求解器读取同一文件，检查米制范围、体积、正交质量、单元数及分区。该阶段不迭代求解。 |

下面以已在 PATH 中配置的 Windows Fluent 为例。先在项目工作目录解析启动器及运行目录。更换 `$stage` 后逐步执行同一段启动代码。核数只作示范，按许可证和系统余量调整，保留系统响应所需资源。

```powershell
$exe = (Get-Command fluent.exe -ErrorAction Stop).Source
$run = (Resolve-Path -LiteralPath ./RUN).Path
$stage = '00_import'
$threads = 4
$flags = @('3ddp', "-t$threads", '-g', '-i', 'run.jou')
if ($stage -ne '50_solver') { $flags += '-meshing' }
$dir = Join-Path $run $stage
$proc = Start-Process -FilePath $exe -ArgumentList $flags -WorkingDirectory $dir -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput (Join-Path $dir 'stdout.log') -RedirectStandardError (Join-Path $dir 'stderr.log')
if ($proc.ExitCode -ne 0) { throw "Fluent failed in $stage" }
Get-ChildItem -LiteralPath $dir -Filter '*.trn'
```

前四阶段在任务成功时输出相应的 `PLAN_OK` 标记。必须同时检查标记、任务状态、错误信息和实际输出文件。遇到 Python 回溯、无效命令、缺失工作流状态或错误区域应停止，避免使用失败后仍被写出的文件。每次运行前确认阶段目录中没有待覆盖文件，避免 Fluent 等待覆盖确认。

导入后可额外使用 NumPy 和 h5py 复核 HDF5 几何。该检查针对 2022 R1 的毫米制三角面导入检查点，检查总体包围盒、圆柱端环、长度、半径及边配对。原始 CAD 的直径、曲面偏差、出口轴线和部件关联仍需单独确认。

```powershell
python "$S/scripts/plan.py" ./RUN/settings.json --inspect ./RUN/00_import/cad.msh.h5 --tolerance-mm 0.05
```

如果只有导入后的标签或区域名需要修正，可在尚未运行下一阶段前编辑 `RUN/settings.json`，随后用上述检查命令重新验证配置。若改动了网格参数或几何，重新生成工作目录并从受影响的最早阶段开始。新的目录中复用检查点时应复制相应阶段的全部文件，并先确认 WTM 状态及绝对 CAD 引用仍有效。

## 预算与验收

`budget.json` 按三个圆柱的轴向端点与径向边界拆分重叠体积，重叠处只计最小尺寸一次。各子区使用体积除以目标尺寸的三次方，区外使用体网格最大尺寸。乘 `core_multiplier` 后，加上 `wall_face_estimate × 层数`，再乘 `reserve_factor`。根据同类试划结果校准这三个估算参数。面网格完成后用实际壁面三角形数更新估算，特别留意数倍增长的局部体加密。

该估算未扣除箭体排量，也不能精确反映过渡层、窄缝与多面体合并效果。`budget_warning` 是筛查提示。单元数上限以最终回读为准。接近上限时先调整大体积尾流区或远场的尺寸，再检查喷流核心和贴壁分辨率。不要默认首层厚度可以放大。

- 在两份回读日志中核对同一单元数、域范围、最小体积大于零、没有孤立或未闭合单元，并查看最低正交质量及其空间位置。毫米制网格转为米后长度缩小 1000 倍，体积缩小 10 亿倍。勿重复缩放。
- `improve_target` 和 `warning_oq` 分别是优化目标和告警配置。任务显示 Up-to-date 仍可能未达到目标。检查最终质量分布、扭曲面、近壁层覆盖率、实际首层高度和与 CAD 的拟合偏差。压缩或局部退层需如实记录。
- 通过近场与喷流区的实际剖面测量核实加密效果，确认 BOI 没有变成物理边界或额外流体区。压力远场的气体模型和入口工况应在正式求解前单独设置。

## 版本与恢复限制

任务名、参数键、`%py-exec` 和菜单路径针对 2022 R1。参考流程中有独立的导入、表面、区域、体网格及两种回读步骤。此模板统一使用原生 BOI 标签控制三个预建圆柱，不写 Fluent 私有 HDF5 设置。新模型的标签、工作流恢复和三个重叠 BOI 需通过小规模试划验证。离线测试只检查配置、命令生成、模拟任务调用及小型几何样本。

若 `require_task` 报检查点状态缺失，在同版界面载入上游检查点及伴随文件。检查 Import Geometry 的源文件引用与任务树。无法恢复时，从 CAD 重新开始，在同一个 Meshing 会话中按 00、10、20、30 的顺序执行各个 journal 的任务行，跳过中间的 `/exit yes` 和重复的 `/file/read-mesh`。保持工作目录位于 `RUN` 的某个阶段子目录，避免与既有输出同名。最后将成品写到 `RUN/30_poly/poly.msh.h5`，再独立启动两次回读。其他版本应先录制对应操作，核对命令、参数与区域匹配后再执行。
