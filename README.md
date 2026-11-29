# Volscope 美股宏观看板

Volscope 是一个中文、自托管的市场观察工具。Python 定时采集数据并生成静态网页。查看网页时无需请求上游行情服务。

| 页面 | 可查看的内容 |
| --- | --- |
| 宏观行情 | 标普 500、纳斯达克 100、道指、VIX、十年期美债收益率、美元指数、黄金和 WTI 原油的最近报价与行情时间 |
| 美元流动性 | SOFR 与 IORB 利差、尾部回购溢价、常备回购、逆回购、准备金及 TGA。展开判断规则可核对“偏紧”“中性”等标签的依据 |
| 每日快照 | 按美东交易日归档波动率与 Put/Call 数据。选择日期后，可调整假设的 VIX 点数查看结果 |
| 社媒与新闻 | ApeWisdom 聚合讨论榜、美联储与美国劳工统计局公告，保留来源及时间 |

## 本地运行

适用于 Linux 或 macOS，使用 Python 3.10 及以上版本。从项目根目录运行：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python dashboard.py
.venv/bin/python -m http.server 8080 --bind 127.0.0.1 --directory site
```

打开 <http://127.0.0.1:8080>。服务默认只在本机回环地址上监听。给其他人开放时，在静态站点前配置 HTTPS 和访问控制，仅发布 `site/` 目录。

## 每日自动刷新

Linux 的 crontab 示例，假设项目目录是 `/opt/volscope`。系统为 UTC 时，下例在 UTC 00:15 刷新，对应美东前一日 19:15 或 20:15。请按实际项目路径和服务器时区调整。

```cron
15 0 * * * cd /opt/volscope && .venv/bin/python dashboard.py
```

收盘归档根据基准行情中出现的交易日回补最近 15 个交易日，美东 18:00 后才纳入当天。美元融资利率与联储资产负债表分别按各来源的日度、周度公布日期更新。行情和社媒更新频率取决于采集计划以及上游可用性。数据缺失时页面会提示，已有的有效读数保留其日期。重复刷新使用同一份 SQLite 归档。

## 数据与使用范围

代码采用 MIT 许可证。运行后从各来源取得的数据适用各自的使用条款。仓库只提供程序及合成测试数据。纽约联储、FRED、Cboe、Yahoo Finance 与 ApeWisdom 的可用性可能随地区和使用条件变化。隔夜融资判断采用自主设定的规则。做市商实际持仓和专有敞口估计不在此版本内。

## 测试

```sh
.venv/bin/python -m unittest discover -s tests
```
