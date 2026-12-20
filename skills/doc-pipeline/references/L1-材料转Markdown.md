待处理文档的地址：
处理结果输出地址：
（可选）OCR 工具位置：

# 任务
把地址内全部材料转成结构清晰、可定位、可复用的 Markdown——目标是让下一环节（清洗、核验、检索、AI 复读）能直接吃，不用再猜版面。按类型分两条管线，产物格式统一。

- 解析线：版面信息在文件结构里，直接解析，不做 OCR。DOCX／DOC／XLSX／XLS／CSV／TXT／MD，以及有文本层的 PDF。
- 识别线：版面只在图上，必须 OCR。扫描版 PDF、JPG／PNG／BMP／TIF（F）。
- PDF 先分流：pymupdf 取前 3 页文本，字符数 >100 判为文本型走解析线（比 OCR 准得多）；否则走识别线。
- 不可处理：DWG、压缩包、加密文档、PPTX → 登记为「未处理」并写原因，跳过，不中断队列。

# 分流表
| 类型 | 管线 | 主工具 | 单元锚点 |
|---|---|---|---|
| 文本层 PDF | 解析 | pymupdf 抽文本 | ## 第 N 页 |
| 扫描 PDF、图片 | 识别 | A／T／B 通道 | ## 第 N 页 |
| DOCX | 解析 | pandoc → python-docx 兜底 | ## 第 N 节（无层级则 ## 段 N） |
| DOC | 解析 | soffice 转 docx 后按 DOCX | 同上 |
| XLSX | 解析 | openpyxl | ## 工作表 <名> |
| XLS | 解析 | xlrd | ## 工作表 <名> |
| CSV／TXT／MD | 解析 | 内置 csv＋编码探测 | ## 段 N（第 a–b 行） |
| PPTX | — | 未支持，只登记 | — |

# 环境与依赖（缺则装，装不上即降级，不硬撑）
1. python --version。缺失或低于 3.10：winget install Python.Python.3.12（包名先 winget search 确认，不得凭印象填）；装不上或被权限拒绝，原样报错并停止。装完 PATH 未刷新时改用 py -3.12 或安装目录绝对路径。
2. 解析线依赖：pip install python-docx openpyxl xlrd -i https://pypi.tuna.tsinghua.edu.cn/simple，失败换默认源重试一次。
3. 可选但有则更好：pandoc --version（有则 DOCX 用它，转换质量最高）；soffice --version（有则处理 .doc）。安装用 winget install（包名以 winget search 结果为准）或官网安装包。两者皆无时 .doc 登记为「未处理」，不猜内容。
4. 识别线依赖：python -c "import rapidocr_onnxruntime,numpy,cv2,pymupdf"，缺则 pip install pymupdf rapidocr_onnxruntime numpy opencv-python -i https://pypi.tuna.tsinghua.edu.cn/simple。
5. GPU 与显存（仅 A 通道）：python -c "import torch;print(torch.cuda.is_available())"，为 True 再查显存。为 False 或显存 <8GB：判 A 不可用，不执行任何 torch／transformers 安装。
6. 落到 B 通道时：先查 <输出地址>/_tools/ocr_mini.py；无则按附录 A 规格现场生成并通过其交付前自检，有则直接复用（不重写）。

# 解析线（先做，成本最低）
## P1 DOCX／DOC
- 有 pandoc 用 pandoc："<in>" -t gfm -o "<out>" --wrap=none --extract-media="<输出>/媒体/<材料名>"；图片落盘，正文保留 ![](路径)。
- 无 pandoc 用 python-docx：按 style.name 还原层级（Heading N → #×N），Normal 作正文，表格转 Markdown 表。
- 修订与批注必须登记（审计重点）：zipfile 直读 word/document.xml，统计 <w:ins 与 <w:del 个数，有则头部写〔含未接受修订 N 处〕；word/comments.xml 存在则写〔含批注 N 条〕。不得静默输出「已接受修订」版本。
- 脚注保留为〔脚注 n：…〕；页眉页脚只登记，不混入正文。
- 分节：按 Heading 1 切 ## 单元；无标题时每 200 段切 ## 段 N。

## P2 XLSX／XLS
- 工作表逐个输出：## 工作表 <名>，表上方写〔区域 A1:E40｜数据行 n｜公式 n 个｜合并区 n 处〕。
- 取值与公式分开读：openpyxl 先 data_only=True 取值，再 data_only=False 取公式串；单元格以 "=" 开头即公式。有缓存值写值；无缓存值写 =公式并注〔无缓存值，需在 Excel 中打开保存后重取〕。
- 合并单元格：按左上值填充，原内容照写，表下注〔合并区：A1:C1 等〕。
- 数字与日期保留原显示：1,234.00 不得改成 1234，日期不转 ISO。
- 空行、空列剔除；单表超 2,000 行截断，头部置「是否截断: 是」并写明截断行号。
- .xls 用 xlrd（仅支持 xls），合并区与公式信息弱于 xlsx，能取多少写多少，取不到的注明。

## P3 CSV／TXT／MD
- 编码逐级试：utf-8-sig → gb18030 → utf-16 → latin-1，捕获 UnicodeDecodeError；实际编码写入头部，产物一律 utf-8。
- CSV 分隔符用 csv.Sniffer 从样本判定，判不出按逗号。
- 原文不改写、不纠错、不摘要；超 5,000 行截断并标注。

# 识别线（通道决策）
| 探测结果 | 通道 | 处置 |
|---|---|---|
| GPU 且显存 ≥8GB，依赖齐或可装 | A | Unlimited-OCR-2，条件触发，附录 B |
| A 不可用，但工具路径有效或能搜到 OCR文档处理工具.py | T | 完整工具，按其自身参数与台账 |
| 上述皆无 | B | 按附录 A 规格现写内置脚本，CPU 可跑 |
| A/T/B 均不可用 | C | 只登记，不生成正文，原样报错 |

# 通道 A：Unlimited-OCR-2（条件触发，非默认）
适用：整本扫描件、跨页内容多、RapidOCR 效果不佳。本地 GPU 推理，零大模型 token；单次请求解析整本，天然带页序。
装环境（仅缺失时；官方验证环境 Python 3.10 + A800-80GB，依赖与调用见附录 B）：
- Windows 必查：pip install torch 默认拉 CPU 轮子，须按本机 CUDA 版本加 --index-url https://download.pytorch.org/whl/cuXXX；装完复核 torch.cuda.is_available() 为 True，否则降级。
- 本机 Python 高于 3.10 且依赖装不上时，建独立虚拟环境（python -m venv 或 uv venv --python 3.10），不污染全局，路径写入汇报。
- 模型下载失败：设 HF_ENDPOINT=https://hf-mirror.com 重试一次；或按 ModelScope 页面上的实际模型 ID 取用。ID 以页面为准——不得凭印象填，不得虚构版本号或许可证类型（许可证以仓库 LICENSE 文件为准）。
跑法：PDF 用 pymupdf 逐页转 PNG，默认 200dpi（小字、密表 300dpi），文件名带页序。整本用 infer_multi 一次请求，单页用 infer。
显存：权重按 3B·bf16 估算约 6GB，长文解码另需显存。单批默认 20 页，OOM 则 20→10→5 对半递减并记录实际批大小；分批结果按页序合并，头部标「分批 N 批」。

# 通道 T：完整工具（存在即用）
有路径用路径；调用 python "<工具>" "<待处理地址>" -o "<输出地址>"（文件、文件夹皆可）。重跑即续跑，全量加 --force。工具内置方向纠正并在 00_OCR处理索引.md 留痕，以其产物为准。

# 通道 B：内置脚本 ocr_mini.py（按附录 A 规格现场生成）
无独显、也没有完整工具时走这条，纯 CPU 可跑。先查 <输出地址>/_tools/ocr_mini.py，存在即复用；不存在则按附录 A 规格现写，写完过其「交付前自检」再执行。调用 python ocr_mini.py "<待处理地址>" -o "<输出地址>"。
生成只做一次：脚本一经落盘并跑通，同一项目后续一律复用、不重写；确需重写时在汇报中说明原因与改动点。路径与 SHA256 前 8 位进汇报单，随底稿留存。
耗时属估算、非实测：单页 0.5–2 秒，方向存疑页最多 9 次推理，整本 100 页约 5–20 分钟。

# 方向校正（仅识别线，识别之前做）
每页先判 0°/90°/180°/270°/左右镜像。判据＝文字行走向、检测框纵横比、版面空白分布、识别置信度。方向未定的一页不得送入识别、不得采信。纠正逐页记录（文件名＋页码＋角度＋是否镜像）。
判方向用轻量检测（附录 A 规格里的 upright()），A 通道只负责识别，两边结果不互相覆盖。

# 产物规范（两条管线同一套头部）
每份材料一个 NNN_材料名.md，头部自证块固定八项，缺项写"无"：
源文件｜类型｜管线／通道｜单元类型（页／节／表／段）｜单元总数｜字符数｜是否截断｜编码／解析器
示例：
源文件: <资料目录>\\合同.pdf
类型: 文本层PDF | 管线: 解析 pymupdf | 单元: 页 共 12 | 字符: 18,432 | 截断: 否 | 编码/解析器: pymupdf 1.27
正文按单元锚点分节，锚点三种：## 第 N 页（PDF／图片）／## 工作表 <名>（Excel）／## 段 N（第 a–b 行）（txt／无标题 docx）。
索引：00_处理索引.md 记全部材料的类型、单元数、字符数、管线、失败原因。B 通道脚本不产此文件（无台账），由汇报单列出清单。

# 自检（跑完必做，不通过不入库）
1. 单元总数 ＝ 已处理单元 ＝ 锚点个数（页／节／表／段各自核对）。
2. 字符数为 0 的单元：标「疑似空白页」或「解析失败」。
3. 乱码检测：产物中 U+FFFD 出现次数 >0 → 报编码或识别异常，单列该文件。
4. Excel：工作表数 ＝ 锚点数；同一表内各行列数一致（合并区已填充）。
5. 明显错序、串行、大面积镜像文本：单独列出，不并入正文结论。
6. 不一致时报不一致，不自行补页、不自行删行。

# 汇报（逐行填，无则写"无"）
环境：Python=__｜pandoc=__｜soffice=__｜rapidocr=__｜GPU=__
管线：解析 __份／识别 A __份／T __份／B __份／未处理 __份
结果：成功 __份／失败 __份｜共 __单元／__字符
单元类型分布：页 __／表 __／段 __
方向纠正：__页（文件名＋页码＋角度）
仍疑似方向异常：__页
疑义页：__条
脚本：__（路径｜SHA256 前 8 位｜首次生成／复用；未走 B 通道写"未使用"）
升级建议：__（每页平均字符数 <200 或总页数 >100 时，提示"可用 A 通道重跑"；其余写"无"）
产物：00_处理索引.md 与各 .md 路径 = __
材料清单：NNN_名称｜类型｜单元数｜字符数
异常：__（原样错误，标明失败阶段：安装／解析／加载／推理／写出）

# 约束
1. 顺序固定：分流 → 解析线 → 识别线（判方向→转正→识别）→ 自检。
2. 原件目录只读：只读取，不改名、不移动、不写入。
3. 不改写、不摘要、不纠错、不跨单元合并内容；数字与日期保留原显示。
4. 每个失败文件都登记，含失败阶段；不静默跳过。
5. 管线必须如实标注：解析成的不许标成识别、CPU 跑的不许标成 GPU、B 通道的输出不许标成 A。
6. 无 GPU、无模型、无权限、无数据时如实报告，不编造单元数、字符数、解析器版本或许可证。
7. 加密文档、损坏文件、PPTX、压缩包一律登记为「未处理」并写原因，不得凭空补内容。

<附录 B：Unlimited-OCR-2 依赖与调用（照此执行，勿改参数）>
安装：
pip install torch==2.13.0 torchvision pillow transformers==4.52.1 huggingface-hub==0.36.0 tokenizers==0.21.4 addict==2.4.0 einops==0.8.2 easydict==1.13

加载（整次会话只做一次）：
import torch
from transformers import AutoModel, AutoTokenizer
model_name = "baidu/Unlimited-OCR-2"
tokenizer = AutoTokenizer.from_pretrained(model_name, trust_remote_code=True)
model = AutoModel.from_pretrained(model_name, trust_remote_code=True, use_safetensors=True, torch_dtype=torch.bfloat16).eval().cuda()

整本一次（image_files 按页序，返回 text 与 token 数）：
text, num_tokens = model.infer_multi(tokenizer, image_files=[页图1, 页图2, ...], output_path="输出目录/材料名", save_results=True)

单页：
text = model.infer(tokenizer, image_file="页图", output_path="输出目录/材料名", save_results=True)
</附录 B>

<附录 A：内置脚本 ocr_mini.py 的生成规格（首次现场生成，落盘后复用）>

# 目标
生成单文件 ocr_mini.py：遍历输入路径下的扫描 PDF 与图片，逐页判定方向、识别、写出带页锚点的 Markdown。纯 CPU 可跑，不依赖 GPU。

# 接口
python ocr_mini.py <路径...> [-o <输出目录>] [--force]
- 路径可多个，可为文件或目录；目录递归。
- 只处理 .pdf .png .jpg .jpeg .bmp .tif .tiff（大小写不敏感）；其余跳过，不报错——docx／xlsx 等解析线格式由主流程处理，不进本脚本。
- 输出目录缺省为 "OCR输出"。
- 产物写入 <输出目录>/OCR文本/NNN_<stem>.md，NNN 为三位序号，从 001 起，按遍历顺序。
- 同名 .md 已存在则跳过并打印 SKIP；加 --force 才重做。
- 结束时打印汇总：OK n / SKIP n / FAIL n。

# 依赖（只允许这四个，禁止换用其他 OCR 引擎）
pymupdf、rapidocr_onnxruntime.RapidOCR、numpy、cv2
该包自带模型权重，正常首次运行不需联网；若实际提示下载，如实上报，不得改用其他引擎绕过。

# API 契约（照此调用，不得臆造返回值结构）
- eng = RapidOCR()；res = eng(img) 返回 (result, elapse)；result 为 None 或列表，每项 it = [box, text, score]，box 为四点坐标。
- PDF：doc = pymupdf.open(p)；逐页 pg.get_pixmap(dpi=150)；取 px.samples / px.height / px.width / px.n；np.frombuffer(...).reshape(h, w, n)，去掉 alpha，RGB 转 BGR 再送引擎。
- 图片：img = cv2.imdecode(np.fromfile(p, np.uint8), cv2.IMREAD_COLOR)。必须这样读；禁止 cv2.imread，中文路径会返回 None。
- 旋转 np.rot90(img, k)、镜像 img[:, ::-1]，结果一律 np.ascontiguousarray。
- 探针缩放 cv2.resize(img, None, fx=0.6, fy=0.6, interpolation=cv2.INTER_AREA)。

# 方向判定（判据与参数不得改）
lines_info(img)：逐框取 min(y) 作行顶、min(x) 作左界；行顶相差 ≤14px 归为同一行；同行按 x 排序、以空格拼接；行间以换行拼接。返回 (文本, 平均置信度, 横框数, 竖框数, 各行行顶)。
横框：w > h×1.2；竖框：h > w×1.2。
score = 去空格字符数 + 置信度×50 + (横框数 ≥ 竖框数 ? +30 : −30)；再加版面判断：若行数 ≥4 且 首行上方留白 > 高×0.12 且 至少 2 行行顶落在下方 25% 以内 且 首行留白 > 尾行留白×2，再 −40。
upright(img)：先识别 1 次；若 置信度 ≥0.55 且 字符数 ≥40 且 横框 ≥ 竖框 且 score ≥ 字符数＋置信度×50，直接采用。否则用 0.6 倍探针跑 4 个旋转 × {原图, 左右镜像} 共 8 路（连同原图共 9 路）取 score 最高；若最高仍是原图且未镜像，采用原结果；否则对原图施加该变换后重识别一次。纠正说明形如 "90度"／"180度"，镜像追加 "+镜像"。
每页都过 upright；纠正记录为 "P<页号>:<说明>"，多条以"；"连接。

# 产物格式（逐字照此，字段顺序不得变）
源文件: <输入路径原样>
类型: 扫描件/图片 | 管线: 识别 B 内置脚本 | 单元: 页 共 N | 字符: C | 截断: 否 | 编码/解析器: rapidocr + pymupdf
方向纠正: <P3:180度；P7:90度+镜像 或 无>
（空行）
## 第 1 页
<该页文本>
## 第 2 页
...

# 健壮性（硬要求）
- 单文件异常不得中断队列：捕获后打印 [i/n] FAIL <路径> <异常>，继续下一个。
- 单页异常不得丢弃整本：该页写入 "[本页识别失败]"，并计入失败页数。
- 每个文件都要有一行结果（OK／SKIP／FAIL），不得静默跳过。
- 原件目录只读：不写入、不改名、不移动。

# 交付前自检（未通过不得交付）
1. python -m py_compile <脚本>，必须无报错。
2. 空目录冒烟：python <脚本> <空目录> -o <临时目录>，应打印"共 0 个文件"且退出码为 0。
3. 真实冒烟（有可测文件时）：任取 1 张图或 1 页 PDF 跑通，输出 .md 字符数 > 0。
4. 汇报：脚本路径、字节数、两轮自检结果、依赖版本。

# 落盘与复用
生成后立即保存为 <输出目录>/_tools/ocr_mini.py，汇报中给出路径与 SHA256 前 8 位。同一项目后续运行直接复用该文件，不重新生成；仅当它报错或材料类型变化时才重写，重写须在汇报中说明原因与改动点。

# 禁止
- 不得改用 paddleocr、easyocr、tesseract 等其他引擎；不得臆造 API 参数或返回结构。
- 不得对识别文本改写、纠错、摘要，不得跨页合并内容。
- 不得省略异常隔离；不得输出空 .md 充作成功。
</附录 A>

<附录 C：解析线关键调用（照此写，勿臆造参数）>
1) 文本型 PDF 判定与抽取
import pymupdf
doc = pymupdf.open(p)
head = "".join(doc[i].get_text() for i in range(min(3, doc.page_count)))

2) DOCX（无 pandoc 时）
from docx import Document
d = Document(p)
层级取 para.style.name（形如 "Heading 1"／"Normal"）
表格取 d.tables；单元格 table.rows[i].cells[j].text；合并单元格需比对 cell._tc 是否同一对象，不可按文本判断

3) 修订与批注（zipfile 直读 XML，python-docx 不提供）
import zipfile, re
z = zipfile.ZipFile(p)
xml = z.read("word/document.xml").decode("utf-8", "ignore")
ins = len(re.findall(r"<w:ins ", xml))
dele = len(re.findall(r"<w:del ", xml))
has_comments = "word/comments.xml" in z.namelist()

4) XLSX
import openpyxl
wb_val = openpyxl.load_workbook(p, data_only=True)    # 缓存值；无缓存时为 None
wb_fx = openpyxl.load_workbook(p, data_only=False)    # 公式串
公式判定：isinstance(v, str) and v.startswith("=")
合并区：ws.merged_cells.ranges（取左上单元格值填充）

5) XLS
import xlrd
wb = xlrd.open_workbook(p); wb.sheet_names(); sh.cell_value(r, c)

6) CSV／TXT 编码与分隔符
逐级 open(p, encoding=e) 试 "utf-8-sig" → "gb18030" → "utf-16" → "latin-1"，捕获 UnicodeDecodeError
分隔符：csv.Sniffer().sniff(样本前 4096 字符)，失败按 ","

7) pandoc 与 .doc 转换
pandoc "<in>" -t gfm -o "<out>" --wrap=none --extract-media="<输出>/媒体/<材料名>"
soffice --headless --convert-to docx --outdir "<dir>" "<in>"
</附录 C>