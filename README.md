# <span style="color:#d00000;font-size:32px">忒拉拉也能看懂的使用教程</span>：<span style="color:#111111;font-size:18px">露米大人才能看懂的使用教程</span>

<p><span style="color:#d00000;font-size:20px">这是一个帮你刷奇波特技次数的 Windows 工具</span>：<span style="color:#111111;font-size:14px">程序用文字识别看游戏画面，自动选宠、进挑战、记次数。每条图鉴任务的目标是 50 次。它只认 16:9 的窗口模式或无边框窗口，比如 1920×1080、1280×720。窗口比例不对时，截图区域会对不上。</span></p>

## <span style="color:#d00000;font-size:26px">1. 先把程序打开</span>：<span style="color:#111111;font-size:16px">安装、检查和第一次启动</span>

<p><span style="color:#d00000;font-size:20px">第一次先双击「安装运行环境.exe」，以后直接双击「奇波助手.exe」</span>：<span style="color:#111111;font-size:14px">不用每次都走 run.bat。安装包负责下载私有 Python 和识别模型，主程序负责打开脚本界面。两个 exe 启动时都会弹出管理员权限确认，这是为了能点击游戏窗口。源码版需要带 Tk 的 Python 3.11：setup.bat 打开安装界面，run.bat 打开主界面。如果双击没反应，先看是不是被杀毒软件拦住了，或者管理员确认被取消了。</span></p>

<p><span style="color:#d00000;font-size:20px">第一次用，选一个空文件夹，再点安装运行环境</span>：<span style="color:#111111;font-size:14px">默认装到 %LOCALAPPDATA%\KiboSkillFarmer\runtime。默认用 CPU，至少留 3 GiB 空间，装完大约 1.4 GiB。安装器会下载 Python 3.11.18、windows-lock.json 里锁定的依赖，以及 PP-OCRv5 模型，三类文件都校验 SHA-256。下载源可以在 PyPI 和清华镜像之间切换，但 Python 和模型来源不会跟着变。安装不会改系统 Python。</span></p>

<p><span style="color:#d00000;font-size:20px">普通电脑选 CPU，有 NVIDIA 显卡再考虑 GPU</span>：<span style="color:#111111;font-size:14px">GPU 需要支持 CUDA 13 的驱动和大约 12 GiB 空间，还会另装 CUDA/cuDNN。只有样例推理里真的跑到 CUDA 才算通过。失败就切回 CPU。把鼠标放到按钮上，窗口底部会显示这个按钮是干什么的。</span></p>

<p><span style="color:#d00000;font-size:20px">安装可以暂停、继续或取消</span>：<span style="color:#111111;font-size:14px">进度条按已下载大小走。失败或取消时，已经下好的文件会留着，方便重试。安装成功后会删掉旧运行环境和下载缓存。如果提示旧文件删不掉，多半是文件还被占用。</span></p>

<p><span style="color:#d00000;font-size:20px">装完先点检查安装结果，通过后就可以关掉安装窗口</span>：<span style="color:#111111;font-size:14px">检查会识别 src/开始挑战.png 里的「开始挑战」，不截游戏、也不点游戏。以后日常使用直接打开「奇波助手.exe」。如果还没装好就打开主程序，会提示先运行安装包。如果用了自定义模型，权重和词表必须已经在本地，否则识别会失败。</span></p>

<p><span style="color:#d00000;font-size:20px">从源码自己打包时，按下面步骤做</span>：<span style="color:#111111;font-size:14px">输出在 dist\安装运行环境.exe 和 dist\奇波助手.exe。打包脚本只带启动需要的脚本、src 图片和默认标定，不会把整个工作目录塞进去。两个 exe 都带管理员权限清单。</span></p>

```powershell
py -3.11 -m venv .build-env
.\.build-env\Scripts\python -m pip install pyinstaller==6.16.0
.\.build-env\Scripts\python -m PyInstaller --noconfirm KiboInstall.spec
.\.build-env\Scripts\python -m PyInstaller --noconfirm KiboAssistant.spec
```

## <span style="color:#d00000;font-size:26px">2. 先选中游戏窗口</span>：<span style="color:#111111;font-size:16px">主界面怎么看，窗口怎么选</span>

<p><span style="color:#d00000;font-size:20px">打开游戏，用 16:9 窗口，再回主界面点刷新并选中游戏</span>：<span style="color:#111111;font-size:14px">主界面左边是看板娘立绘，右边从上到下是 1. 游戏进程/窗口选择、2. 图鉴标定与数据扫描、3. 图鉴-仓库-任务 数据列表、4. 仓库标定与数据扫描、图鉴数据手动编辑、5. 脚本运行。游戏最小化时刷新也找不到窗口。选错窗口时，后面的扫描和脚本都会对不上。</span></p>

<p><span style="color:#d00000;font-size:20px">列表里一开始就是 214 条任务，次数先是 0</span>：<span style="color:#111111;font-size:14px">内置图鉴有 216 个物种编号。苗鸡 012/012A、菜鸡 013/013A 游戏里任务是分开的，但文字识别分不清，所以本地各共用一条，一共 214 条。其他 A/B 编号分开计，比如 083A 乌尔、083B 乌尔·狼神降临。异色、星彩前缀和原名共用进度。重启不会把次数清零。图鉴扫描写入后，列表显示游戏里的累计次数；没扫描前只是本地记录。</span></p>

## <span style="color:#d00000;font-size:26px">3. 先标定图鉴，再扫描图鉴</span>：<span style="color:#111111;font-size:16px">把游戏里的次数抄进列表</span>

<p><span style="color:#d00000;font-size:20px">点图鉴区域标定，对照预览把框画对</span>：<span style="color:#111111;font-size:14px">标定窗口先显示默认预览，再截游戏画面后框选。总览要框卡片网格、右翻页和关闭按钮，网格必须包含每张卡片左上角编号。详情页要框第一条技能任务的标题、进度和关闭按钮。可用总览预览、详情预览切换示例图。内置 1920×1080 标定，其他 16:9 会等比缩放。框偏了就会读错编号或读不到进度。</span></p>

<p><span style="color:#d00000;font-size:20px">打开图鉴总览第一页，再点图鉴数据扫描</span>：<span style="color:#111111;font-size:14px">扫描会逐页读编号。012A、013A 跳过，011A 正常统计。黑色剪影不点开，进度记 0。其余卡片点开后只读第一条技能任务。没做完记 x/3、x/10、x/50 里的 x，做完的 50次 记 50。标题和进度可能分成两行，短标题完成时 50次 也可能跟在同一行。身份只认总页编号，包括 083B 这种带字母的编号。认错编号就会把次数写到别的宠物上。</span></p>

<p><span style="color:#d00000;font-size:20px">扫到一条就立刻写进列表，中途失败也不撤回</span>：<span style="color:#111111;font-size:14px">每识别成功一条，就覆盖该任务的进度和解锁状态，并刷新列表，不改仓库位置。未解锁任务在位置列显示加粗的未解锁图鉴。扫描中途失败或停止时，已经写下的进度会保留，这是故意这样设计的。想重来就再扫一遍。</span></p>

<p><span style="color:#d00000;font-size:20px">图鉴扫得慢或老失败，就去图鉴数据扫描设置里改等待</span>：<span style="color:#111111;font-size:14px">默认识别延迟 2 秒、翻页间隔 2 秒、重试 5 次、最多 12 页。进入总览或详情后先等识别延迟再检测，没检测到就再等同样间隔。连续 5 次都检测不到会停下来并弹出警告。中途可用强制停止快捷键结束，默认 Ctrl+C。图鉴延迟可以大于 10 秒；保存后再启动也会保留，不会把整份设置打回默认值。全部录完会提示可以开始录仓库。</span></p>

## <span style="color:#d00000;font-size:26px">4. 再标定仓库，再扫描仓库</span>：<span style="color:#111111;font-size:16px">记下每只奇波在哪一格</span>

<p><span style="color:#d00000;font-size:20px">点仓库区域标定，按预览把各个框画全</span>：<span style="color:#111111;font-size:14px">窗口打开时不会自动截图。左边列出全部识别区并载入已保存选区，右边先显示默认预览，红字提醒预览界面要和游戏一致。点截取游戏画面后，右边换成当前截图。框选后点保存，点退出关闭。已有个人标定优先。16:9 窗口通常不用重标；不是 16:9 时界面上的选区显示为 0，但不会删掉已保存的 16:9 标定，改回 16:9 后会重新载入。</span></p>

<p><span style="color:#d00000;font-size:20px">框有偏差就重新截图，再点对应那一行的截取</span>：<span style="color:#111111;font-size:14px">先切到对应游戏画面，再截取游戏画面，然后在右侧拖动框选并保存。选角界面要框 1、2、3 号角色旁的宠物槽和「开始挑战」，按钮框要包含完整文字。奇波小屋要框左右翻栏箭头、栏号和上半部四行。列表滚到底后，再框底部新露出的两行。刚进挑战要框「点击任意处关闭」。退出和编队调整要框重试、编队调整和确认按钮。前 4 行在列表顶部框，后 2 行在滚到底后框。程序按每行平均切成 5 格再逐格认名字。</span></p>

<p><span style="color:#d00000;font-size:20px">打开奇波小屋，把列表滚到顶部，再点仓库数据扫描</span>：<span style="color:#111111;font-size:14px">当前窗口选区齐全才能开始，缺一块就不会扫。默认从第 1 号扫到第 20 号奇波小屋，每座 6 行 × 5 格，空位也记。实际栏数在仓库数据扫描设置的仓库总栏数里改。扫描时让游戏留在前台，别动鼠标键盘。小屋编号连续三次核对失败会停，原因写在状态栏。仓库没变动就不用反复扫。重新标定后要再扫一次仓库。</span></p>

<p><span style="color:#d00000;font-size:20px">扫完后在导入预览里核对，没问题再点导入</span>：<span style="color:#111111;font-size:14px">勾选疑似相似只显示名字接近的条目。空格显示为 (空)，同名只显示第一条。橙色名字不在图鉴里。导入时跳过空位、图鉴外名称和未确认数据，只写入图鉴内名称的位置，不改次数。这次没扫到的奇波还留在任务列表里，位置显示加粗的未拥有。列表可用 Ctrl+A 全选。取消、强停或扫描失败都保留旧位置和进度。名字识别不准时，先检查 6 个行框有没有盖住名字，再适当加大识别延迟。完整图鉴名可以略低于默认 0.80；缺字或截断时，只有图鉴里能唯一对上才写入，对不上或同时像好几个名字就显示 (空)。</span></p>

## <span style="color:#d00000;font-size:26px">5. 要改次数或位置，就用手动编辑</span>：<span style="color:#111111;font-size:16px">列表筛选和保存规则</span>

<p><span style="color:#d00000;font-size:20px">在任务列表里搜索、排序，选中后再到手动编辑里改</span>：<span style="color:#111111;font-size:14px">可按图鉴顺序、宠物名称、任务进度、位置排序，也可降序。隐藏完成会收起已经 50 次的任务。选中一条或多条后，改进度并点保存。导入仓库后，可以给单个任务填完整的栏、行、列。保存不会删除任务，也不会清空进度。</span></p>

<p><span style="color:#d00000;font-size:20px">两个奇波抢同一个格子时，确认覆盖就行</span>：<span style="color:#111111;font-size:14px">目标位置已有别的宠物时，确认后该位置分给当前任务。原来那只的进度还在，位置变成未拥有。空位可以直接保存。位置没填全时保存按钮不会亮。</span></p>

## <span style="color:#d00000;font-size:26px">6. 回到选角界面，再点开始脚本</span>：<span style="color:#111111;font-size:16px">自动刷次数时程序实际在做什么</span>

<p><span style="color:#d00000;font-size:20px">游戏回到选角界面，再点开始脚本</span>：<span style="color:#111111;font-size:14px">程序从点击时列表里看得见、有位置、进度低于 50 的任务中选宠。默认按图鉴顺序，搜索和排序会改变这次的范围和顺序。勾选智能匹配时，每队优先搭配进度接近的奇波。没位置、没解锁或已经 50 次的任务不会被选上。</span></p>

<p><span style="color:#d00000;font-size:20px">开始后不要动鼠标键盘，让它自己点</span>：<span style="color:#111111;font-size:14px">程序按仓库扫描记下的栏号、上下半区和坐标选宠。点「开始挑战」「点击任意处关闭」「重新挑战本间」「编队调整」或确认按钮后，会再认一次按钮文字。文字还在就再点，连续两次认不到才进入下一步。关闭提示消失后按住 W 并开始前进计时，入场等待结束后按两次 Shift。松开 W 后连按 Q，再依次等并按 2、3、Esc。每次 Esc 后识别「重新挑战本间」，没认到就按间隔再试，默认最多 5 次。次数用完仍没认到会安全停止，这一轮进度不记。</span></p>

<p><span style="color:#d00000;font-size:20px">一队没刷完就重试本间，整队满 50 再换下一队</span>：<span style="color:#111111;font-size:14px">当前队伍还有未完成任务时重试本间。整队达成目标后确认编队调整，认出「开始挑战」后从 1 号槽开始选下一队。编队确认后如果停在选角界面，检查「开始挑战」区域有没有包含完整文字，程序靠这个按钮的识别结果确认已经回来。</span></p>

<p><span style="color:#d00000;font-size:20px">想停就点停止脚本，或者按强制停止快捷键</span>：<span style="color:#111111;font-size:14px">停止脚本会先问你是否确定。强制停止快捷键在仓库数据扫描设置里，默认 Ctrl+C。脚本还在跑时直接关窗口会被拦住，要先停下来。中途停下时，已经确认完成的轮次会留下，没确认的轮次不加次数。</span></p>

## <span style="color:#d00000;font-size:26px">7. 跑不稳就去改设置</span>：<span style="color:#111111;font-size:16px">每个等待项管哪一段</span>

<p><span style="color:#d00000;font-size:20px">点仓库数据扫描设置，按自己电脑的快慢改等待</span>：<span style="color:#111111;font-size:14px">仓库这边的延迟一般要在 0 到 10 秒之间，超时可以到 600 秒。翻页、画面检查和 Esc 重试间隔必须大于 0。填超范围会提示设置无效，不会保存。</span></p>

<p><span style="color:#d00000;font-size:20px">进本太快或太慢，先改入场等待和前进时长</span>：<span style="color:#111111;font-size:14px">入场等待是关闭提示消失并按下 W 后、第一次 Shift 前的等待。两次 Shift 之间用 Shift 双按间隔。前进时长是按住 W 的目标时间；计时结束时如果第二次 Shift 还没按，W 会等到第二次 Shift 后再松开。</span></p>

<p><span style="color:#d00000;font-size:20px">选宠点空了，就加大到页刷新等待、下滚刷新等待或滚轮时间</span>：<span style="color:#111111;font-size:14px">到页刷新等待是确认小屋栏号后、滚动或点奇波前的等待。滚轮时间把一次 -10 滚动拆开完成，仓库扫描和任务选宠共用；例如 0.5 秒大约半秒内分 10 次发送。切换等待是各角色槽停留时间，Q 连按间隔是每次点 Q 后的等待。</span></p>

<p><span style="color:#d00000;font-size:20px">Esc 后老认不到重试按钮，就改 Esc 重试间隔和最大尝试次数</span>：<span style="color:#111111;font-size:14px">次数用尽仍没认出重试按钮时，任务停止且不记本轮进度。界面图片匹配置信度控制重试按钮、编队确认和返回主页按钮的图片匹配，默认 0.8，范围 0 到 1。图片模板在程序目录的 src 里，缺图或截错都会匹配失败。</span></p>

<p><span style="color:#d00000;font-size:20px">识别日志太多或太少，就开关 debug</span>：<span style="color:#111111;font-size:14px">debug 默认开启。仓库扫描、图鉴扫描和开始脚本各自只保留最近 3 次运行日志；debug 打开时，这 3 次对应的裁剪图也一起保留，更早的整次记录会删掉。关掉 debug 后不再生成裁剪图，文本日志仍会写。查识别问题时再打开。</span></p>

## <span style="color:#d00000;font-size:26px">8. 出问题先按这几条查</span>：<span style="color:#111111;font-size:16px">常见失败原因</span>

<p><span style="color:#d00000;font-size:20px">找不到游戏窗口，就取消最小化，再点刷新重选</span>：<span style="color:#111111;font-size:14px">程序按窗口标题匹配。开了多个同名窗口、或者标题变了，都会选不中或选错。</span></p>

<p><span style="color:#d00000;font-size:20px">按钮点了没反应，先看游戏是不是还在前台</span>：<span style="color:#111111;font-size:14px">扫描和脚本都要操作游戏窗口。窗口被挡住、分辨率中途改变、或者标定和当前窗口不一致时，点击会落到错误位置。</span></p>

<p><span style="color:#d00000;font-size:20px">次数没加上，先看是不是安全停止了</span>：<span style="color:#111111;font-size:14px">Esc 重试耗尽、识别失败或手动停止时，未确认的一轮不加次数。图鉴扫描则是认出一条写一条，失败前已经写入的次数会留下。</span></p>

## <span style="color:#d00000;font-size:26px">9. 数据都在用户目录里</span>：<span style="color:#111111;font-size:16px">备份、恢复和多开</span>

<p><span style="color:#d00000;font-size:20px">要找存档，就在资源管理器打开 %LOCALAPPDATA%\KiboSkillFarmer</span>：<span style="color:#111111;font-size:14px">pet_data.json 按图鉴任务保存名称、编号、进度、解锁状态和仓库位置。settings.json 保存界面设置。config.yaml 保存 OCR 配置。ocr_debug/regions.json 保存仓库标定，ocr_debug/catalog_regions.json 保存图鉴标定。运行日志和截图在 ocr_debug/runs 里，按仓库扫描、图鉴扫描、开始脚本分开，每类只留最近 3 次。图片模板仍从程序目录的 src 读取。</span></p>

<p><span style="color:#d00000;font-size:20px">第一次启动时，旧的任务数据和旧设置不会被带过来</span>：<span style="color:#111111;font-size:14px">如果程序目录里还有 config.yaml 或 ocr_debug/regions.json，会先备份到用户目录的 backups/legacy-*，再复制缺少的文件。任务列表和界面设置从当前默认值开始。已经生成的新图鉴数据不会因为重启被清零。</span></p>

<p><span style="color:#d00000;font-size:20px">重装前先备份用户目录，恢复时先关掉程序再放回去</span>：<span style="color:#111111;font-size:14px">直接覆盖正在使用的文件可能写坏。要同时开两份互不影响的数据，启动前把环境变量 KIBO_DATA_DIR 设成另一个文件夹的绝对路径。路径不是绝对路径时，程序会拒绝启动。</span></p>

<p><span style="color:#d00000;font-size:20px">————忒拉拉</span><span style="color:#111111;font-size:14px">/ ————露米大人</span></p>
