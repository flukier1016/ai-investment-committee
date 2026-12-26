# 变更日志

本文件按可验收里程碑记录已经合并的产品与工程能力。项目尚未建立统一的产品
发布版本或 Git tag；规格、包和引擎各自的版本号不作为本日志的里程碑版本，运行
记录仍以 Git SHA 作为 `code_version`。每条能力都引用仓库内可直接定位的 pytest
测试函数或 Playwright 测试标题。

## 维护纪律

1. 每个合并到 main 的功能或修复变更范围必须更新“未发布”，或直接加入当天的
   里程碑；纯文档、测试整理和工程杂务可不单列。
2. 每条能力使用 `路径::测试函数或测试标题` 引用至少一个验收测试；不接受只写
   测试文件、人工截图或“已验证”。
3. 发布里程碑时只移动“未发布”条目并补日期，不改写历史验收名。
4. 后端 CI 按一次 PR/push 的聚合变更范围检查：只要受管的运行或构建路径发生
   变化，本文件必须新增一个带验收引用的能力条目；不要求 PR 内每个原子提交
   分别改日志。

## 未发布

- **手机上的桶名不再叠在一起**：日更图里 Foreign 和 Commodities 原先挨着，换一套更宽的字体就会压住。现在窄图把桶名竖过来。溯源页战略底仓的 Commodities 原先比格子宽，字伸进旁边的进度条，宽字体上会被盖住一截。现在这一列按字宽留够。
  验收：`frontend/e2e/chart-palette.spec.ts::图表里的文字互不压住`、
  `frontend/e2e/layout-contrast.spec.ts::九个页面夜间文字对比度达标`。

- **命令行溯源把编号和哈希原样打出来**：表格一窄，信号编号和内容哈希会折成两行，复制出来对不上。现在这几项各占一行，不再从中间断开。请求一直发不完时，英文界面写明是请求来得太慢。
  验收：`tests/backend/test_traceability.py::test_report_and_cli_print_the_content_hash_of_every_input`、
  `tests/backend/test_cli.py::test_trace_reads_record_and_keeps_all_views_signals_hashes_and_full_method_names`、
  `tests/backend/test_public_guard.py::test_a_request_that_never_finishes_is_let_go`。

- **限流按实际占用的算力记账**：算好的结果再看一遍原先也占名额，溯源页每打开一次就用掉一次，打开六百次全站
  就算不了；周频回测和跑一次决策记得一样多；按编号打开没落库的决策却完全不限。现在算好的不计，月频回测
  计 3 次、周频计 10 次，按编号重算另记一本账、另排一队，排队已满没算成的退还名额。
  验收：`tests/backend/test_public_guard.py::test_requests_that_compute_nothing_do_not_use_up_the_allowance`、
  `tests/backend/test_public_guard.py::test_a_backtest_counts_by_how_many_periods_it_runs`、
  `tests/backend/test_public_guard.py::test_opening_unsaved_decisions_has_its_own_allowance`、
  `tests/backend/test_public_guard.py::test_a_full_queue_does_not_cost_the_visitor_their_allowance`。

- **换个写法不再算新的来源**：带端口的地址、同一户能随意换的 IPv6 地址、自己多写一行的转发头，原先都会被当成
  另一个来源，各拿一份额度；只发一半就停住的请求 10 秒后回 408，不再一直占着连接。
  验收：`tests/backend/test_public_guard.py::test_client_is_whoever_the_platform_says_it_is`、
  `tests/backend/test_public_guard.py::test_a_request_that_never_finishes_is_let_go`。

- **下架一个资产，旧账不再拖垮网站**：结果账本里有条目用到已下架的资产时，原先每次运行决策、打开命中率都
  报错；现在跳过那一条，照原样留着并写进日志。账本默认只留最近 300 条，原先 2000 条写满后，每次运行决策
  光读写账本就要 0.27 秒。
  验收：`tests/backend/test_public_guard.py::test_an_entry_whose_asset_was_delisted_does_not_stop_the_rest`。

- **磁盘写满、只读或进程被强杀，都不丢记录**：换新记录时先另存旧的、写好新的才替换，原先先挪走旧的，磁盘一满
  两份都没有；卷变成只读时各页照常显示；几个进程同时存同一份决策只留一份；强杀留下的临时文件会清掉。
  验收：`tests/backend/test_public_guard.py::test_the_old_record_stays_when_its_replacement_cannot_be_written`、
  `tests/backend/test_public_guard.py::test_a_read_only_volume_still_serves_every_page`、
  `tests/backend/test_public_guard.py::test_writers_wait_for_another_process_to_finish`、
  `tests/backend/test_public_guard.py::test_what_a_killed_process_left_half_written_is_cleaned_up`。

- **同一个编号不再有两套数字**：资产换了归类，或当时缺的输入后来补上，编号都可能不变，原先仍返回旧结果；现在
  归类计入价格面板的内容摘要，缺过输入的记录打开时重算。驾驶舱和利差台也以落库的那份记录为准，决策清单
  列出每份记录的引擎版本。
  验收：`tests/backend/test_traceability.py::test_moving_an_asset_to_another_bucket_outdates_stored_records`、
  `tests/backend/test_traceability.py::test_a_record_made_while_an_input_was_missing_is_redone_when_it_arrives`、
  `tests/backend/test_traceability.py::test_every_page_shows_the_stored_record`。

- **观点的上限和融合一起求解**：原先解出全部观点的推力之后再逐条截断，被截掉的观点留下一批用来抵消它的反向
  推力。滞胀情景里 Black-Litterman 判断中国股票该降 68 个基点，落库的后验却是升 15 个；把看空它的观点调高
  置信度，仓位反而从 0 加到 4.4%。现在上限和方向纪律写进同一个目标函数一起解，提高一条观点的置信度不会再
  削弱它自己，未采纳的观点由 44 条减到 11 条（月度回测 479 条里）。组合年化由 0.60% 到 0.97%，最大回撤由
  −4.20% 到 −3.75%。引擎版本升到 v1.7.0，旧记录打开时按新口径重算。
  验收：`tests/backend/test_property_black_litterman.py::test_raising_confidence_never_weakens_the_view`、
  `tests/backend/test_property_black_litterman.py::test_views_at_a_limit_equal_textbook_views_with_less_confidence`。

- **委员会的说法和数字对得上**：碰到上限的观点原先一律写“判断比采纳量更强”，不设限时方向相反的也这么写；专家冲突
  给的“净偏离”是风控之前的数，有几处连方向都反了；“风控投影”是触发后的汇总行，却被各处当成又一条规则多算一次。
  现在三处都按落库的数字写，周报和溯源页的同一个权重也不再差 0.1。
  验收：`tests/backend/test_property_views.py::test_the_committee_says_only_what_the_figures_show`、
  `tests/backend/test_outcomes_committee.py::test_every_page_counts_the_same_triggered_rules`、
  `tests/backend/test_api.py::test_pages_get_the_stored_numbers_not_a_rounded_copy`。

- **归因、投影和业绩公式按定义逐项核对**：原先改错其中一处，只有接口样本会变，说不出错在哪里；现在每一段归因、
  后验收益、组合波动、投影距离、夏普和换手都在测试里按定义独立重算。同时修正两处：τ 调到千万分之一时权重会跟着变，
  某类资产的上限压到零时观点的资产份额是随机的。溯源页的后验收益标明是相对现金的超额收益。
  验收：`tests/backend/test_property_views.py::test_every_attribution_segment_is_that_views_own_push`、
  `tests/backend/test_property_views.py::test_tau_cancels_out_of_the_weights`、
  `tests/backend/test_property_constraints.py::test_group_limits_are_enforced_by_the_projection_not_by_rounding`。

- **网站更新后，还开着的旧页面也走得下去**：页面改成打开时才下载之后，网站一更新，开着的旧页面再点别的页会一直
  报错；现在说明原因，点“重新加载”就好。浏览器禁用站点存储时原先整页空白，现在照常打开。
  验收：`frontend/e2e/navigation.spec.ts::页面文件没下到时说明原因，重新加载就能打开`、
  `frontend/e2e/navigation.spec.ts::浏览器禁用站点存储时照常打开，语言仍能切换`。

- **手机上图表的提示框读得全**：回测净值图原先按屏宽抽样，手机上提示框会缺一两条策略，数字还是旁边几天的；
  情景和利差台的提示框会伸出屏幕。现在五条线都在，数字就是那一天的，也不出屏。
  验收：`frontend/e2e/chart-palette.spec.ts::手机上回测图的提示框五条线都在，数字就是当天的`、
  `frontend/e2e/chart-palette.spec.ts::手机上图表的提示框不出屏`。

- **委员会的每条质疑都能点到出处**：页面写着“每条可回跳血缘”，专家冲突和风控触发这两类却没有按钮；现在冲突能
  逐条打开互相矛盾的观点，风控能跳到闸门那一栏。抽屉开着切换语言，内容也跟着换。
  验收：`frontend/e2e/a11y-visibility.spec.ts::委员会的每条质疑都能点到它说的那一处`、
  `frontend/e2e/a11y-visibility.spec.ts::抽屉开着切换语言，里面的内容也跟着换`。

- **配置页的结果说清楚是哪一次算的**：算完再改参数，旧结果标明已经过时；协方差窗口比历史长时，写明实际只有多少
  天；用箭头调数字时从现在的值加减，不再从 504 跳到 519。
  验收：`frontend/e2e/navigation.spec.ts::结果卡只属于算它的那个情景，链接打开的就是那一份`、
  `frontend/e2e/navigation.spec.ts::协方差窗口比历史长时，结果里说明没有取满`。

- **界面上的说法和数字对得上**：0.00% 不再标成上涨的红色；明细资产展开后整张可见；“风控段合计”改为单边挪动的
  权重，原先一买一卖各算一次；“交易次数”改为“已平仓次数”；调仓日的“最大偏离”注明是调仓前的。
  验收：`frontend/e2e/layout-contrast.spec.ts::涨跌幅按显示的位数是零，就不标红绿`、
  `frontend/e2e/layout-contrast.spec.ts::明细表展开后整张都看得到，不用在小框里滚`。

- **周末的决策不再倒回周五买入**：宏观数据常在周末公布，用它做的决策在结果账本里却从上周五收盘起算
  收益；现在按下一个交易日的收盘建仓。持有期内的行情后来修订了，已解算的结果也跟着重算。
  验收：`tests/backend/test_outcomes_committee.py::test_weekend_decision_is_bought_at_the_next_close`、
  `tests/backend/test_outcomes_committee.py::test_revised_prices_reopen_resolved_entries`。

- **缺一个读数就弃权，不再猜方向**：国债收益率缺一天，ERP 会从看多翻成看空；最近一期 PMI 缺了，整次决策
  直接报错。现在缺哪个信号的读数，哪个信号就弃权并写进降级记录；行情有缺口则中止，写明哪天哪只。
  验收：`tests/backend/test_property_no_lookahead.py::test_a_missing_reading_abstains_instead_of_guessing`、
  `tests/backend/test_property_no_lookahead.py::test_a_gap_in_visible_prices_stops_the_decision`。

- **历史情景的六个页面逐页查前视**：换掉或删掉情景日期之后的数据，再先打开别的情景，页面内容必须一字不差。
  原先只查了引擎，页面取错日期不会被发现。
  验收：`tests/backend/test_property_no_lookahead.py::test_every_page_of_a_past_scenario_ignores_later_data`。

- **利差台年化和回测同一口径**：原先按每年 252 行折算，而面板一年有 261 行，还把算不出 z 的日子当成零收益，
  盈亏都被缩小 4% 到 10%；现在按日历时间年化，从能算出 z 的那天算起。
  验收：`tests/backend/test_spread_desk.py::test_annualised_return_follows_the_calendar`。

- **手机上的英文界面不再挤作一团**：漂移归因图的类别名原先叠在一起，新增上限行的“移除”按钮被切掉，利差台展开的
  交易明细只看得到第一列；现在都完整显示。五个图表页在中英文和三档宽度下逐页查文字有没有互相压住。
  验收：`frontend/e2e/chart-palette.spec.ts::图表里的文字互不压住`、
  `frontend/e2e/layout-contrast.spec.ts::手机上新增的上限行、展开的交易明细都在屏幕里`。

- **观点的影响算得全、对得上**：溯源页每类资产的“净影响”原先只加直接点到这一类的观点，漏了别的观点
  按底仓比例筹资带来的挪动，滞胀情景里中国债券显示 -5.0，实际是 -0.9 个百分点；现在算上全部观点，
  并单列分摊的部分。工作台第四步的合成公式补上同一项，原来照着算权重合计不是 100%。没被采纳的观点
  显示中性色的 0.0，不再是代表加仓的红色 +0.0。
  验收：`frontend/e2e/app.spec.ts::观点的净影响和归因去向都加得起来`。

- **每个抽屉都能追到输入**：点观点行或归因段，抽屉里直接有来源信号的版本、参数、输入摘要和推导，
  原先只有编号和一句理由；信号强度改用观点倾斜的同一口径，并显示出来。
  验收：`frontend/e2e/app.spec.ts::观点和归因的抽屉都带来源信号的版本、参数和输入摘要`、
  `tests/backend/test_property_views.py::test_signal_strength_is_the_share_of_the_tilt_limit_its_view_uses`。

- **观点矩阵滑到哪里都看得懂**：从“计算过程”切到矩阵时原先停在表格中段，固定的首列还盖住标题栏；现在
  换标签从头看起，往下、往右滑时资产名和观点名都留着，手机上首列收窄，能同时看两列。
  验收：`frontend/e2e/layout-contrast.spec.ts::观点矩阵滑动时标题栏、资产名和观点名都看得到，换标签从头看起`。

- **驾驶舱打开时不再跳版**：命中率首次要算几秒，算完时净值图和漂移图原先会整体换位；现在先排好同一份版面，
  手机上也不跳（英文原先往下移 130 像素），说明改成一句话。
  验收：`frontend/e2e/layout-contrast.spec.ts::命中率还在算的时候，驾驶舱的版面已经定好`。

- **约束配不出来时说明是哪一条**：原先一律提示“单资产上限×资产数 ≥ 债券底仓”，而债券只有 5 只，
  上限 3% 时照提示检查没有问题，却仍然无解；现在直接写出差在哪条、差多少，波动率目标过低也会说明。
  验收：`tests/backend/test_property_constraints.py::test_infeasible_limits_name_the_one_that_does_not_fit`。

- **算不了的日期不占名额**：早于可用历史的日期和参数填错一样，不再占用公开演示的计算次数。
  验收：`tests/backend/test_public_guard.py::test_requests_that_compute_nothing_do_not_use_up_the_allowance`。

- **免交易带的文字看得清**：日更和驾驶舱图里“免交易带 1.5%”的说明原先会被曲线从字上穿过，现在写在图外右侧。
  验收：`frontend/e2e/chart-palette.spec.ts::免交易带的文字不被曲线穿过`。

- **英文界面的最终结论是英文**：总览、配置、溯源、情景、周报五页的结论原先在英文界面里仍是中文，现在按引擎的固定句式写成英文；认不出的旧句子照原文显示。
  验收：`frontend/e2e/i18n-consistency.spec.ts::最终结论在英文界面里写成英文`。

- **图表刻度看得全**：驾驶舱净值图和利差台叠加账本在部分宽度下，最右边的日期被画布边缘切掉，现在留足边距。
  验收：`frontend/e2e/chart-palette.spec.ts::图表的刻度文字不被画布边缘切掉`。

- **决策时点不再写成当天开盘**：决策用的是当天收盘价，记录却盖着 09:30 的时间戳，等于自称提前知道
  收盘；现在只写日期，溯源页显示“某日收盘”。
  验收：`tests/backend/test_property_no_lookahead.py::test_decision_stamp_does_not_predate_the_prices_it_used`。

- **英文界面从头到尾是英文**：27 个资产名、性格问卷、情景说明、利差台规则和各页口径说明都补上英文，
  原先切到英文后仍是中文；引擎写进决策记录的理由和结论保持中文原文，页脚写明，并标出语言供读屏软件切换。
  验收：`frontend/e2e/i18n-consistency.spec.ts::接口里的固定文字都有英文词条`、
  `frontend/e2e/i18n-consistency.spec.ts::九个页面的英文界面不露中文`。

- **配置页填什么算什么**：单个资产的上限可以填 0（不持有）、可以清空重填，原先填 0 会被悄悄丢掉，
  清空又弹回旧值；每个数字标出可填范围，与接口约束一致；结果卡只属于算它的那个情景，链接打开的
  就是那一份。性格问卷给出的单一资产上限最多 35%，原先有四种类型写成 45%。
  验收：`frontend/e2e/navigation.spec.ts::敞口上限可以清空重填，填 0 就不持有`、
  `frontend/e2e/navigation.spec.ts::结果卡只属于算它的那个情景，链接打开的就是那一份`、
  `tests/backend/test_api.py::test_config_page_limits_match_the_schema`、
  `tests/backend/test_api.py::test_config_defaults`。

- **保存过配置的人知道哪一页用了它**：总览、驾驶舱、情景、日更、周报和利差台固定按默认配置计算，
  现在写明这一点；旧版页面存下的配置只丢掉不合规的字段，不再让首页打不开。
  验收：`frontend/e2e/navigation.spec.ts::只有改过的配置才算自定义，固定按默认配置算的页面会说明`、
  `frontend/e2e/navigation.spec.ts::保存的配置算不出来时，可以一键改用默认配置`。

- **出错时有路可走**：九个页面的报错说明原因并给出重试，跟着界面语言走，不再贴出网关的 HTML；
  溯源页出错时情景选择还在，情景已下线就换成默认情景，不认识的网址回到首页。
  验收：`frontend/e2e/navigation.spec.ts::服务忙时说明原因，情景选择还在，重试后恢复`、
  `frontend/e2e/navigation.spec.ts::情景列表没取到时可以重试`、
  `frontend/e2e/navigation.spec.ts::报错跟着界面语言走，不贴网关原文`、
  `frontend/e2e/navigation.spec.ts::已经下线的情景换成默认情景`、
  `frontend/e2e/navigation.spec.ts::不认识的网址回到决策溯源`。

- **溯源页在手机、键盘和英文下都能看全**：工作台和抽屉改用原生对话框，打开时背景不可用，按 Esc
  一次退一层，焦点回到原处；手机上看得到委员会质询的正文，明细表横向滑动时资产名留着；英文的
  桶名不再被截断；往下翻页时侧栏留在原处。
  验收：`frontend/e2e/a11y-visibility.spec.ts::工作台打开时背景不可用，Esc 一次只退一层，焦点回到原处`、
  `frontend/e2e/a11y-visibility.spec.ts::从抽屉跳到工作台，直接停在这条观点上`、
  `frontend/e2e/layout-contrast.spec.ts::手机上：质询正文看得到，标题不压住层号，明细表横向滑动时资产名留着`、
  `frontend/e2e/layout-contrast.spec.ts::往下翻页时侧栏留在原处`。

- **情景说明与数据一致**：复苏情景原写“股债利差处于高分位、低配久期债券”，数据却是三年低位、债券不变；
  三个情景改写为当天已公布的 PMI、CPI 和各方法的方向，数字由测试与引擎核对。
  验收：`tests/backend/test_acceptance.py::test_scenario_description_matches_the_engine`。

- **公开演示更难被一个人拖垮**：限流改为只数真正开算的请求，填错参数、访问不存在的路径不再
  占用全站名额；来源按托管平台写的地址识别，访客自己填的转发头不作数；429 写明真要等多久。
  自定义回测单独排队，占满了也挡不住别人打开总览和驾驶舱；命中率首次回填要跑 54 期决策，
  同时到的访客现在共用一次计算。
  验收：`tests/backend/test_public_guard.py::test_requests_that_compute_nothing_do_not_use_up_the_allowance`、
  `tests/backend/test_public_guard.py::test_client_is_whoever_the_platform_says_it_is`、
  `tests/backend/test_public_guard.py::test_custom_backtests_cannot_shut_out_the_pages_everyone_shares`、
  `tests/backend/test_public_guard.py::test_simultaneous_first_visits_compute_the_history_once`。

- **自定义回测的决策也点得开**：回测列出的编号原先只有默认配置能打开，自定义配置的一个都
  打不开；现在参数按编号里的摘要另存，逐期都能回溯。落库之后数据或引擎变过的记录，按编号
  打开时也重算，不再与其他页面显示两套数字。
  验收：`tests/backend/test_traceability.py::test_custom_backtest_decisions_can_be_opened_with_their_own_parameters`、
  `tests/backend/test_traceability.py::test_revised_history_replaces_the_stored_result`。

- **写错的参数会说出来**：不认识的字段照旧忽略，但列在响应的 `ignored_fields` 里；
  `true/false` 不再被当成 1 和 0；残缺的 Unicode 字符得到可读的错误说明，不再返回 500。
  验收：`tests/backend/test_request_validation.py::test_unknown_fields_are_ignored_out_loud`、
  `tests/backend/test_request_validation.py::test_booleans_are_not_numbers`、
  `tests/backend/test_request_validation.py::test_broken_unicode_gets_a_readable_answer`。

- **坏文件和写满的磁盘不再让页面一直报错**：读不懂的缓存、记录和账本条目跳过并重算；磁盘
  写不进去时照常返回刚算出的结果，也不留下临时文件。
  验收：`tests/backend/test_public_guard.py::test_unreadable_files_are_recomputed_not_served_as_errors`、
  `tests/backend/test_public_guard.py::test_one_unreadable_ledger_row_does_not_break_the_rest`、
  `tests/backend/test_public_guard.py::test_full_disk_still_returns_the_result_and_leaves_no_debris`。

- **动量观点只持有同向资产**：桶内各资产原先按动量分数的绝对值加权，“看多”会买进正在下跌的
  资产，跌得越多买得越多，1184 条腿里有 154 条与自身动量相反。现在只取与观点同向的分数
  归一，与设计稿的“正分截面归一”一致；默认情景目标权重单边变动 0.59 个百分点，委员会
  组合年化由 0.56% 到 0.60%。引擎版本升到 v1.6.0。
  验收：`tests/backend/test_property_views.py::test_momentum_view_only_holds_assets_moving_with_it`。

- **信号卡片与计算同一个置信度，弃权写全**：动量卡片原先显示另一套公式算的 48%，实际进入
  Ω 的是 53% 至 57%，现在显示后者的平均；Risk Parity 是先验，没有置信度，不再显示固定
  的 85%。时钟和股债利差没有表态的资产桶全部列为弃权，不再只写外汇。
  验收：`tests/backend/test_property_views.py::test_signal_card_shows_the_confidence_that_reaches_omega`、
  `tests/backend/test_property_views.py::test_every_bucket_is_either_spoken_for_or_abstained`。

- **“专家意见冲突”只算真的反对**：一条观点加仓时其他桶都会小额减仓，原先这也算反对意见，
  54 期乘 7 个桶全部被判成冲突；现在只有两条已采纳的观点直接对同一桶给出相反方向才算，
  剩 126 处。
  验收：`tests/backend/test_outcomes_committee.py::test_conflict_means_two_views_disagree_about_the_same_bucket`。

- **后验收益与目标权重同源**：溯源页的“后验收益”原先把被截断和被弃用的观点按原始强度算
  进去，与权重对不上：默认情景中国债券写成 −70bp，实际采纳的观点对应 +4bp。现在只计入
  实际采纳的强度，由它反推出来的组合再按底仓比例扣掉观点多用的资金，就是投影前的目标。
  验收：`tests/backend/test_property_black_litterman.py::test_reported_posterior_only_counts_the_views_that_moved_the_weights`。

- **说明文字与计算一致**：股债利差处在中性区间时弃权是正常结论，不再记成“输入降级”；被
  弃用的观点写明是被相关资产上更强的观点压过，而不是“同资产”；日更窗口内没有调仓时写
  没有，不再把建仓日当成最近一次调仓。回测页按实际频率写周度、月度或季度，配置页注明
  计价币种、回撤容忍和免动带各自只用在哪里，单独调 τ 不改变权重。
  验收：`tests/backend/test_degraded_inputs.py::test_neutral_valuation_is_an_opinion_not_a_missing_input`、
  `tests/backend/test_property_constraints.py::test_no_trade_band_decides_every_rebalance`。

- **年化按日历时间计算**：演示数据每年约 261 行，回测却按 252 行一年折算，完整自然年的收益
  也被缩小：等权组合 2023 年实际下跌 11.42%，页面写 11.09%。现在收益、分折和年化换手都
  按日历天数折算，完整年份显示的就是当年收益；波动仍按 252 日年化，与事前波动同一口径。
  委员会组合年化由 0.54% 到 0.56%，年化换手由 0.96 到 1.00 倍。引擎版本升到 v1.4.0。
  验收：`tests/backend/test_backtest_accounting.py::test_annualised_figures_follow_the_calendar`。

- **利差台不再漏掉窗口之前开的仓位**：每个策略原先从最近 504 个交易日的第一天空仓开始模拟，
  之前就开着的仓位凭空消失：2022 年 10 月中美利差仍持有 2021 年 6 月开的仓，页面却写“近
  两年无成交记录”。现在从能算出信号的第一天起连续模拟，窗口只用来截取展示和统计；仍
  持有的交易也列出来，平仓日写“持有中”。默认情景中美利差近两年 Sharpe 由 0.77 到 0.86，
  成交由 6 笔到 7 笔。
  验收：`tests/backend/test_spread_desk.py::test_positions_opened_before_the_window_are_not_forgotten`、
  `tests/backend/test_spread_desk.py::test_past_trades_do_not_depend_on_when_you_look`。

- **旧结果不会冒充当前结果**：决策编号里没有引擎版本和完整的数据摘要，历史数据被修订或
  算法升级后，同一编号仍返回磁盘上的旧结果。现在每条记录写明引擎版本，并与输入数据集的
  内容摘要合成计算依据；依据不同就重新计算，旧记录改名留档而不是覆盖，结果账本里的旧
  条目也同时替换。溯源页、纪要和命令行都能看到引擎版本。
  验收：`tests/backend/test_traceability.py::test_revised_history_replaces_the_stored_result`、
  `tests/backend/test_traceability.py::test_engine_upgrade_replaces_records_and_ledger_entries`、
  `tests/backend/test_traceability.py::test_superseded_records_are_bounded`。

- **命中率来自固定样本，历史情景只看当时**：驾驶舱的命中率原先把访客自己跑的决策也算进去，
  换着参数反复运行就能改变别人看到的数字；切到 2022 年的情景，显示的仍是截至 2026 年的
  统计和 2026 年 7 月的事件日历。现在只统计默认配置的逐期回测，历史情景只计入当时已经
  到期的结果，事件只列决策日起两周内的，没有就说明没有。
  验收：`tests/backend/test_outcomes_committee.py::test_visitors_cannot_move_the_published_hit_rate`、
  `tests/backend/test_outcomes_committee.py::test_historical_scenario_only_sees_outcomes_known_by_then`、
  `tests/backend/test_outcomes_committee.py::test_backfill_drops_entries_of_a_retired_default_config`、
  `tests/backend/test_api.py::test_event_calendar_only_covers_the_two_weeks_after_the_decision`。

- **战略底仓的风险预算用实际持仓计算**：桶间求解原先假设桶内等权、协方差不收缩，实际持有
  的却是逆波动率组合，中国债券投影前的风险贡献只有 8.3%，不到预算的 12.5%，页面却写着
  “等于风险预算”。现在用实际桶内份额聚合同一份收缩协方差，六个桶投影前的风险贡献逐个
  等于预算。这会改变数字：默认情景底仓现金由 10.8% 到 13.3%，单只资产最多变动 2.6 个
  百分点，组合事前波动由 2.96% 到 2.79%；三个情景的七桶立场都不变，回测年化由 0.45% 到
  0.54%，最大回撤由 −4.52% 到 −4.20%。引擎版本升到 v1.3.0，缓存的旧结果不再使用。
  验收：`tests/backend/test_property_risk_parity.py::test_unconstrained_book_really_has_the_budgeted_risk`、
  `tests/backend/test_property_risk_parity.py::test_strategic_signal_discloses_contributions_before_and_after_projection`。

- **现金下限真的是下限**：配置页的“现金下限”原先只是战略底仓的起点，债券底仓设得高或战术
  观点压现金时，目标现金会低于它（下限 50%、债券底仓 60% 时只剩 32.9%，页面不提示）。
  现在它和债券底仓一样进入投影、6 位舍入和风控清单，两者相加超过 100% 时返回 400 并说明
  原因。风控清单同时改了两处：“已触发”和“未发生裁剪”不再同时出现；几只资产一起触顶时，
  “最接近上限”显示哪一只不再由求解噪声决定。
  验收：`tests/backend/test_property_constraints.py::test_cash_floor_is_a_limit_not_just_a_starting_point`、
  `tests/backend/test_property_constraints.py::test_rounding_never_takes_the_residual_below_the_cash_floor`、
  `tests/backend/test_property_constraints.py::test_projection_line_agrees_with_the_rules_it_summarises`。

- **波动预算收得很紧也能求解**：目标波动在 1% 至 3% 时，风控投影的求解器会数值失败，决策
  和回测接口直接返回 500。这是本批放大投影目标时引入的，由独立审查发现；现在换成等价的
  范数约束再解一次，真正不可行的配置仍返回 400 并说明原因。
  验收：`tests/backend/test_property_constraints.py::test_tight_volatility_budget_is_solved_not_crashed`、
  `tests/backend/test_property_constraints.py::test_backtest_survives_a_tight_volatility_budget`、
  `tests/backend/test_property_constraints.py::test_rounding_residual_never_pushes_a_full_group_over_its_limit`。

- **四档宽度与夜间可读性**：九个页面在 390、820、1366、1920 像素下都不横向溢出，日夜
  两套主题的文字对比度都达到 WCAG AA。原先两套主题合计 23 处文字不达标（多数
  在夜间，最低 1.8:1），图表也沿用日间的深色；现在图表按主题取色，与 CSS 变量逐个核对。手机上
  图例排成一行可翻页、表格首列固定、日更时间线会换行。免交易带的虚线原先被取整画到
  1% 处，现在画在 1.5%。
  验收：`frontend/e2e/layout-contrast.spec.ts::九个页面四档宽度都不溢出，日间文字对比度达标`、
  `frontend/e2e/layout-contrast.spec.ts::九个页面夜间文字对比度达标`、
  `frontend/e2e/chart-palette.spec.ts::图表色值与两套主题的 CSS 变量逐个一致`、
  `frontend/e2e/chart-palette.spec.ts::免交易带画在它自己的数值上，不被取整到 1% 或 2%`。

- **从任一调仓日点进溯源**：回测、日更、周报、驾驶舱和总览里的决策编号变成链接，打开
  的就是当天那次决策。接口报错显示一句说明而不是原始 JSON；本地保存的配置损坏、
  旧请求后返回、单个页面渲染出错都不再影响其他页面；配置页可以逐字输入数字。页面和
  图表库改为打开时才下载，首屏脚本由 497 kB 降到约 108 kB（gzip）。
  验收：`frontend/e2e/navigation.spec.ts::回测调仓日点进去就是当天那次决策的溯源`、
  `frontend/e2e/navigation.spec.ts::打不开的决策编号说明原因并给出退路`、
  `frontend/e2e/navigation.spec.ts::先发后到的旧响应不会盖掉当前页面`、
  `frontend/e2e/navigation.spec.ts::本地保存的配置损坏时页面照常打开`、
  `frontend/e2e/navigation.spec.ts::配置页可以逐字输入数字，离开时才拉回边界`。

- **页面上的决策编号都能打开**：回测、日更、周报和驾驶舱展示的编号来自现算的决策，
  原先逐个返回 404。现在默认配置的决策按编号重放：先核对编号与当前数据、默认配置
  一致，再原样算回；API、Markdown 纪要和命令行共用。自定义配置的编号把参数摘要从
  6 位加长到 12 位，默认编号不变；同一编号下输入或参数不同时拒绝返回，不再拿别人
  的结果顶替。
  验收：`tests/backend/test_traceability.py::test_every_displayed_decision_id_can_be_opened`、
  `tests/backend/test_traceability.py::test_replay_reproduces_the_original_record`、
  `tests/backend/test_traceability.py::test_replay_never_answers_for_an_id_it_cannot_prove`、
  `tests/backend/test_traceability.py::test_same_id_with_different_inputs_is_refused`。

- **逐数据集内容摘要**：每条信号的每个输入多一个 `content_hash`，覆盖该数据集 as-of
  可见的全部内容。原先所有输入写的是同一个整份指纹，而它只看最新一行，历史数据
  被修订也看不出来。溯源页、纪要和命令行都显示；旧记录没有这个字段仍可打开。
  验收：`tests/backend/test_traceability.py::test_content_hash_covers_one_dataset_and_ignores_the_future`、
  `tests/backend/test_traceability.py::test_report_and_cli_print_the_content_hash_of_every_input`。

- **公开演示的资源上限**：请求体最大 64 KB；回测和日更同一时刻只重算一份，相同请求
  共用结果，排队满了返回 503（周频回测要占 7 到 8 秒 CPU，原先可以并发触发）。被限流
  拒绝的来源不再留下记录，伪造来源地址刷不爆内存。回测、日更缓存各最多 100 份，
  结果账本最多 300 条，回测回填的历史不淘汰；账本文件损坏时另存留证，不再静默
  清空。决策索引不再每次重读全部文件，利差台结果进缓存。
  验收：`tests/backend/test_public_guard.py::test_forged_clients_leave_no_state_once_refused`、
  `tests/backend/test_public_guard.py::test_oversized_bodies_are_refused`、
  `tests/backend/test_public_guard.py::test_identical_requests_share_one_computation`、
  `tests/backend/test_public_guard.py::test_full_compute_queue_answers_503_instead_of_piling_up`、
  `tests/backend/test_public_guard.py::test_damaged_ledger_is_set_aside_not_overwritten`。

- **接口输入校验**：as-of 只收 `YYYY-MM-DD`，“now”“20260709”、带时区或不存在的日期返回
  422（原先有的 500，有的被解析成别的时点）；参数里的 NaN 和无穷、超出上限的本金、
  成本、协方差窗口和风险厌恶系数返回 422，响应不再回显原始输入。敞口上限里写错的
  资产名原先被悄悄忽略，现在报错；填 0 表示剔除，不再让投委会评审崩溃。约束互相
  矛盾时回测也返回说明清楚的 400；不是决策编号的路径一律 404。
  验收：`tests/backend/test_request_validation.py::test_only_calendar_dates_are_accepted_as_asof`、
  `tests/backend/test_request_validation.py::test_non_finite_numbers_are_refused_with_valid_json`、
  `tests/backend/test_request_validation.py::test_zero_cap_removes_the_asset_and_the_review_still_works`、
  `tests/backend/test_request_validation.py::test_ids_that_are_not_decisions_are_not_found`。

- **接口样例可重新导出并防过期**：新增 `scripts/export_api_samples.py`，从空存储开始
  按固定顺序调用真实接口，重写 `docs/api_samples/` 全部 12 份样例；耗时、创建时间和
  代码版本写成固定值，口径不变时重复导出没有差异。原样例自 7 月起缺少周报立场、
  账本立场命中率等字段。测试逐字段比较样例与当前接口，过期即失败。
  验收：`tests/backend/test_api_samples.py::test_samples_match_the_current_api`、
  `tests/backend/test_api_samples.py::test_comparison_actually_notices_changes`。

- **观点命中与桶立场同一口径**：零超额不算命中。原先看空观点遇到零超额会被记成
  命中，看多则不会；观点方向改用落库的信号倾斜，旧记录仍由 Q 减先验锚反推。
  验收：`tests/backend/test_outcomes_committee.py::test_zero_excess_is_not_a_view_hit_in_either_direction`、
  `tests/backend/test_outcomes_committee.py::test_view_direction_comes_from_the_persisted_tilt`。

- **观点算式可用落库数字复算**：每条观点新增 `tilt`、`tilt_raw` 和置信度推导；Q 的
  推导写明截断前的倾斜和是否触及 ±1.2% 上限（原先时钟观点的算式代进去是 +2.32%，
  页面却写 +1.2%；ERP 的算式和倾斜连符号都相反）。置信度按 4 位小数落库，Ω 只由
  落库的置信度和观点方差算出，代回公式的误差从最多 6.2% 降到 1e-5。ERP 说明如实写
  可见的交易日数，不足三年时注明；动量说明写清形成期 252 日、跳过最近 21 日。
  旧记录缺少新字段仍可读取。
  验收：`tests/backend/test_property_views.py::test_q_text_states_the_raw_tilt_and_whether_it_was_capped`、
  `tests/backend/test_property_views.py::test_omega_can_be_recomputed_from_persisted_confidence_and_variance`、
  `tests/backend/test_property_views.py::test_black_litterman_can_be_replayed_from_the_record_alone`、
  `tests/backend/test_property_views.py::test_momentum_matches_its_definition_and_skips_the_last_month`。

- **风控投影与落库舍入解到位**：投影目标函数的量级只有 1e-9，低于求解器默认容差，
  会提前停在离最优解最多 4.8 个基点的地方，本来合规的组合也会被挪动 2 个基点并记成
  风控动作；放大目标后按 KKT 条件核对，误差在 2e-7 以内（波动预算绑定时约 2e-6）。6 位舍入改为在约束内完成：
  残差只给仍有余量的资产，不会把刚好顶在上限的资产推过界（原先 756 组参数里有 32 组
  越界，最多 2e-6），找不到合法去处就报错。归因闭合改为检查归还残差之前的真实误差，
  漏记一段观点会报红。阈值标签如实写 7.5%，不再四舍五入成 8%。默认配置的
  `decision_id` 不变；默认情景的单资产权重最多变化 1 个基点，55 个月末里最多 5.1 个基点。
  验收：`tests/backend/test_property_constraints.py::test_projection_leaves_feasible_portfolios_untouched_and_is_idempotent`、
  `tests/backend/test_property_constraints.py::test_projection_is_the_nearest_portfolio_not_just_a_compliant_one`、
  `tests/backend/test_property_constraints.py::test_persisted_weights_never_cross_a_limit`、
  `tests/backend/test_property_constraints.py::test_rounding_residual_skips_assets_that_are_already_full`、
  `tests/backend/test_property_constraints.py::test_guardrail_labels_state_the_configured_limit_exactly`。

- **Risk Parity 求解改为循环坐标下降**：原先用数值梯度的 L-BFGS-B 且不检查是否收敛，
  风险贡献误差约 1e-5，协方差换个单位权重就会变；现在误差在 1e-12 以内，整体缩放
  严格不变，不收敛就报错。信号推导同时写出投影前后的风险贡献：投影前等于预算，
  投影到约束集之后中国债券实际约 7.7%（预算 12.5%）、外汇约 32%（预算 25%）。
  验收：`tests/backend/test_property_risk_parity.py::test_risk_contributions_equal_budgets_and_weights_sum_to_one`、
  `tests/backend/test_property_risk_parity.py::test_weights_do_not_change_when_covariance_is_rescaled`、
  `tests/backend/test_property_risk_parity.py::test_strategic_signal_discloses_contributions_before_and_after_projection`。

- **利差台统一仓位口径**：状态、多空腿、总敞口和叠加净值改为同一次逐日模拟的结果。
  原先状态写“做收敛”（应当做空比价）时腿却显示做多分子，没有持仓的策略也计入总
  敞口，净值按每个策略 100% 名义滚动而页面只显示约 10% 的腿，2025 情景近两年净值
  因此掉到 0.26。现在每个策略两腿名义合计占净值 10%，按开仓日可见的波动率倒数分配，
  仓位方向决定腿的正负，空仓显示“空仓”；z 一天内越过平仓带也会平仓；开平仓各按
  成交名义收 10bp。叠加台约束改为展示实际总敞口、净敞口和近两年波动是否在限额内，
  去掉从未执行的“允许净做空：否”。
  验收：`tests/backend/test_spread_desk.py::test_convergence_trade_matches_hand_calculation`、
  `tests/backend/test_spread_desk.py::test_jump_through_the_close_band_still_closes_the_trade`、
  `tests/backend/test_spread_desk.py::test_state_legs_and_exposure_describe_the_same_position`、
  `tests/backend/test_spread_desk.py::test_open_position_pnl_can_be_replayed_from_prices_and_legs`。

- **回测与驾驶舱口径修正**：净值从首个调仓日的 1.0 起算，首日亏损计入最大回撤
  （委员会 −4.48% 改为 −4.52%）；数据最后一天不再当成调仓日，它没有持有期却曾
  计入换手（年化换手 0.972 改为 0.967，回测 55 期改为 54 期）；驾驶舱年内涨跌改用
  上年末收盘做基数（原先用当年首个交易日，最多差 4.8 个百分点），净值曲线和当前
  回撤按情景的 as-of 截断，历史情景不再显示之后的走势；日更不再把窗口首日建仓
  计成一次调仓。回测和日更的缓存键加入输入文件内容和引擎版本，数据或算法变了
  不会读到旧结果。
  验收：`tests/backend/test_backtest_accounting.py::test_nav_starts_at_one_and_first_day_loss_counts_as_drawdown`、
  `tests/backend/test_backtest_accounting.py::test_every_rebalance_has_a_holding_period`、
  `tests/backend/test_backtest_accounting.py::test_cockpit_uses_previous_year_close_and_never_shows_later_nav`、
  `tests/backend/test_backtest_accounting.py::test_cache_key_changes_with_config_data_and_engine`。

- **无前视反证测试**：把 t 日之后的行情、ERP、宏观换成乱数或直接删掉，t 日的整份
  决策记录、利差台、日更、周报和回测历史必须一字不差；改动 t 日当天的数据则必须
  变化，证明前一条不是因为引擎没读数据。后端测试改写临时目录，不再读写本机
  `data/runs`。
  验收：`tests/backend/test_property_no_lookahead.py::test_decision_is_unchanged_when_the_future_is_scrambled_or_missing`、
  `tests/backend/test_property_no_lookahead.py::test_macro_release_is_invisible_until_its_publish_date`、
  `tests/backend/test_property_no_lookahead.py::test_backtest_history_does_not_change_when_later_prices_change`。

- **风控三视角跨平台确定性修复**：中性视角的换手代理、桶级偏离、可解释比例与
  桶内残余改为只由落库的 6 位小数权重派生并落回 6 位精度（桶级 prior 取
  `prior.w_strategic` 的桶聚合，不再引用全精度聚合后再舍入的 `attribution.prior`），
  杜绝 1e-7 级求解器硬件差异经近似相等两量的比值放大成 1e-5、与固定 fixture 精确
  相等偶发失败；`docs/api_samples/decision_bundle.json` 随新舍入口径同步更新且逐字节
  确定。仅稳定派生展示值，不改 `decision_id`、权重或裁决计分。
  验收：`tests/backend/test_risk_perspectives.py::test_neutral_derivation_is_stable_at_persisted_precision`、
  `tests/backend/test_risk_perspectives.py::test_record_derivation_is_deterministic_exact_and_non_mutating`、
  `tests/backend/test_risk_perspectives.py::test_committee_and_bundle_add_views_without_changing_record_or_verdict`。

- **可访问性与暗色可见性补强**：利差台策略行改为键盘可达，支持 Enter/Space 展开
  并暴露 `aria-expanded`；技术工作台 dialog 与 tablist 的 `aria-label` 改走 `tf()`，
  读屏在 EN 下不再念中文；情景信号卡与回测委员会高亮行背景改用主题令牌
  （`--surface-2/3`），替换暗色下几乎不可见的写死 rgba。
  验收：`frontend/e2e/a11y-visibility.spec.ts::利差台策略行键盘可达并可回车展开（M4）`、
  `frontend/e2e/a11y-visibility.spec.ts::技术工作台 aria-label 走 tf 而非硬编码中文（M3）`、
  `frontend/e2e/a11y-visibility.spec.ts::信号卡与高亮行背景走主题令牌而非写死 rgba（M1）`。

- **界面文案国际化补全**：英文模式下 Black-Litterman Model 一律保留完整全称，不再
  被截成 "Assembly / fusion / views / Bayesian"；组合驾驶舱「未来事件带」事件名改走
  `t()`，EN 下不再残留中文短标签；月均 α 与利差台基点单位随语言取值（基点 / bp）；
  决策溯源归因抽屉「观点ID」与闭合尾串补齐中英。
  验收：`frontend/e2e/i18n-consistency.spec.ts::EN 词典里 Black-Litterman 始终带 Model 全称`、
  `frontend/e2e/i18n-consistency.spec.ts::组合驾驶舱未来事件名随语言翻译（H3）`、
  `frontend/e2e/i18n-consistency.spec.ts::基点单位随语言取值，不写死 bp（M5）`。

- **前端图表配色纪律**：五个含 ECharts 的页面（回测、组合驾驶舱、日更、情景、
  利差台）的图表颜色统一取自 `meta.ts` 的 SOLID 常量与随主题取值的
  `chartTheme()`，暗色主题不再被写死的亮色网格线（旧 `#dde4db`）刺穿；利差台
  策略记分牌 Sharpe 柱改为红涨绿跌方向，与本页收益列及全站一致。前端只改渲染
  配色，不触碰任何后端业务数字。
  验收：`frontend/e2e/chart-palette.spec.ts::图表页颜色只走 SOLID / chartTheme，无写死 hex 与亮色网格`、
  `frontend/e2e/chart-palette.spec.ts::图表在暗色主题下正常渲染（网格随主题重构未破坏图表）`。

- **LLM 客户端瘦身基建**：固定三类 provider 共用一套惰性
  OpenAI-compatible transport；默认路径零可选 SDK，安全运行身份进入有效配置
  指纹。内容寻址 trace 以私有权限原子落盘，同调用 first-write-wins 并可重放；
  本阶段不接真实新闻或决策权重链。
  验收：`tests/backend/test_llm_foundation.py::test_registry_is_frozen_and_contains_exactly_three_provider_types`、
  `tests/backend/test_llm_foundation.py::test_effective_config_fingerprint_preserves_default_and_tracks_llm_identity`、
  `tests/backend/test_llm_foundation.py::test_sdk_factory_receives_fixed_endpoint_timeout_and_native_max_retries`、
  `tests/backend/test_llm_foundation.py::test_runtime_mock_call_persists_then_replays_without_factory_or_sdk`、
  `tests/backend/test_llm_foundation.py::test_runtime_replay_rejects_schema_valid_cache_with_bogus_citation`、
  `tests/backend/test_llm_foundation.py::test_public_api_cannot_enable_llm_or_spend_server_credentials`、
  `tests/backend/test_llm_foundation.py::test_replay_serializes_same_call_and_concurrent_distinct_calls_survive`。

## 2026-07-12 · 交付队列 1–7

- **五档立场刻度**：由确定性代码统一生成七桶立场，周报、权重层和结果命中统计
  共用同一枚举；旧决策记录仍可加载。
  验收：`tests/backend/test_stance.py::test_four_stance_thresholds_and_both_sides`、
  `tests/backend/test_stance.py::test_old_decision_record_defaults_and_consumers_share_central_stances`、
  `frontend/e2e/stance.spec.ts::L3 逐桶展示后端五档立场并支持中英移动端`。

- **确定性决策纪要**：从已落库决策生成五段式 Markdown，完整保留三层权重、
  观点参数、归因、护栏与血缘，并通过只读 API 导出。
  验收：`tests/backend/test_report.py::test_report_is_byte_deterministic_and_covers_five_sections_and_three_layers`、
  `tests/backend/test_report.py::test_report_api_returns_canonical_markdown_and_missing_id_is_404`。

- **可追溯命令行**：提供 run、backtest、trace、report 四个直调确定性引擎的命令，
  trace 可从归因下钻到观点、信号和输入哈希。
  验收：`tests/backend/test_cli.py::test_entrypoint_and_help_register_exact_four_commands`、
  `tests/backend/test_cli.py::test_trace_reads_record_and_keeps_all_views_signals_hashes_and_full_method_names`。

- **Docker 一键复现**：Node 构建前端、Python 非 root 运行，同一服务托管 API 与
  SPA；只读根文件系统下仅持久化命名运行卷，并保留 Git 修订血缘。
  验收：`tests/backend/test_docker.py::test_dockerfile_multistage_paths_non_root_and_health_contract`、
  `tests/backend/test_docker.py::test_compose_build_run_non_root_health_and_volume_persistence`。

- **风控三视角点评**：激进、保守、中性三组点评完全由波动预算利用率、距上限
  余量和换手代理确定性生成；前端直接展示后端值并使用共同中性色。
  验收：`tests/backend/test_risk_perspectives.py::test_record_derivation_is_deterministic_exact_and_non_mutating`、
  `frontend/e2e/risk-perspectives.spec.ts::三人格固定展示后端值并支持中英移动端`、
  `frontend/e2e/risk-perspectives.spec.ts::三人格亮暗主题只使用共同中性色且不套涨跌类`。

- **新闻 point-in-time 前置契约**：按调用方 as-of 过滤未来新闻；回测对无时间新闻
  fail-closed，live 保留无时间新闻。旧展示资讯补保守日末代理时间，但尚未接入
  MarketSlice、输入指纹、信号或真实新闻源。
  验收：`tests/backend/test_news_asof.py::test_future_articles_are_filtered_and_boundary_is_visible`、
  `tests/backend/test_news_asof.py::test_backtest_drops_every_missing_publish_ts_without_published_fallback`、
  `tests/backend/test_news_asof.py::test_live_keeps_missing_in_place_but_still_filters_known_future`。

- **CHANGELOG 纪律**：按日期和交付里程碑回填历史能力；能力条目只能引用仓库内
  可解析的验收测试，后续受管运行或构建路径的变更范围必须新增能力条目。
  验收：`tests/backend/test_changelog.py::test_every_changelog_entry_has_resolvable_acceptance_test`、
  `tests/backend/test_changelog.py::test_product_change_range_adds_changelog_capability`。

## 2026-07-11 · 确定性运营闭环

- **决策结果账本与委员会复核**：决策经历 pending 到 resolved 的幂等生命周期，
  委员会论据保留可回链引用，前端展示正反检验与结果账本。
  验收：`tests/backend/test_outcomes_committee.py::test_pending_then_resolve_lifecycle`、
  `tests/backend/test_outcomes_committee.py::test_committee_review_refs_are_traceable`、
  `frontend/e2e/app.spec.ts::委员会正反检验与结果账本`。

- **结构化模型降级契约**：模型缺失、异常、幻觉引用或自由文本象限一律降级或
  拒绝，战术输入缺失时只允许显式 abstain 与确定性先验回退。
  验收：`tests/backend/test_llm_contract.py::test_client_exception_degrades_to_abstain_never_freetext`、
  `tests/backend/test_llm_contract.py::test_hallucinated_citation_rejected`、
  `tests/backend/test_degraded_inputs.py::test_all_tactical_missing_falls_back_to_prior`。

- **数据与约束失效保护**：未来数据不得进入切片，不可行约束响亮失败，新增字段
  的决策记录仍可 JSON 往返加载。
  验收：`tests/backend/test_data_guards.py::test_slice_never_contains_future_data`、
  `tests/backend/test_robustness.py::test_infeasible_constraints_fail_loud_not_invalid_weights`、
  `tests/backend/test_robustness.py::test_decision_record_json_roundtrip_with_new_fields`。

## 2026-07-11 · 原子持久化修复

- **决策记录并发写入**：每次保存使用唯一临时文件和原子替换，并发读取不再看到
  半写 JSON。
  验收：`tests/backend/test_robustness.py::test_store_save_concurrent_no_partial_reads`。

- **结果账本并发写入**：结果账本使用每次写入唯一的临时文件，消除并发写入者
  抢占固定临时路径的竞态。
  验收：`tests/backend/test_outcomes_committee.py::test_outcomes_concurrent_writes`。

## 2026-07-11 · 五方法三层可运行基线

- **确定性三层配置引擎**：Risk Parity 战略底仓与 Time Series Momentum、
  Merrill Lynch Investment Clock、Equity Risk Premium 战术观点经
  Black-Litterman Model 融合，资产、桶、类别和预算中性归因严格闭合；同一输入
  得到同一决策。
  验收：`tests/backend/test_acceptance.py::test_asset_weights_sum_to_one`、
  `tests/backend/test_acceptance.py::test_attribution_closure_after_guardrails`、
  `tests/backend/test_acceptance.py::test_determinism`。

- **市场数据时点纪律**：合成市场、宏观与风险溢价数据按 as-of 切片，发布日前的
  宏观数据不会进入历史决策。
  验收：`tests/backend/test_acceptance.py::test_point_in_time_no_future_leak`、
  `tests/backend/test_data_guards.py::test_slice_never_contains_future_data`。

- **九模块与三层溯源前端**：首页展示信号、观点和权重的完整链路，支持观点矩阵、
  血缘回链、27 项明细资产、中英双语和移动端，并只显示五个英文全称方法名。
  验收：`frontend/e2e/app.spec.ts::三层同屏 + 顶部最终结果在前`、
  `frontend/e2e/app.spec.ts::可见区域不出现方法简称`、
  `frontend/e2e/app.spec.ts::技术工作台：P 矩阵 27 列 + 行跳计算`。
