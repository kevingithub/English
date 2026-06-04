# BBC 6 Minute English downloader

这个小工具会把 BBC Learning English 的 6 Minute English 单集下载到本地，适合个人学习归档。

它默认使用公开 RSS：

```text
https://podcasts.files.bbci.co.uk/p02pc9tn.rss
```

每一集会保存到独立文件夹，通常包含：

- `audio.mp3`: 音频文件
- `transcript.pdf`: BBC 页面提供的 transcript PDF
- `transcript.txt`: 从页面或 PDF 尽量提取出来的纯文本
- `summary.txt`: 如果纯文本提取失败，会保存 RSS 摘要和提示
- `metadata.json`: 标题、发布日期、原始链接等信息

## 用法

下载最新 5 集：

```bash
python3 bbc_6min_downloader.py
```

下载最新 20 集：

```bash
python3 bbc_6min_downloader.py --limit 20
```

先只查看会下载哪些内容：

```bash
python3 bbc_6min_downloader.py --limit 10 --dry-run
```

指定输出目录：

```bash
python3 bbc_6min_downloader.py --limit 10 --output downloads/bbc_6min_english
```

只下载文本/PDF，不下载音频：

```bash
python3 bbc_6min_downloader.py --limit 10 --skip-audio
```

## 纯文本 transcript

脚本不强制安装第三方库。它会按这个顺序尝试生成 `transcript.txt`：

1. 从单集网页提取 transcript 文本
2. 如果下载到了 `transcript.pdf`，用系统里的 `pdftotext` 转文本
3. 如果安装了 Python 包 `pypdf`，用 `pypdf` 转文本

如果你发现只有 `transcript.pdf` 没有 `transcript.txt`，可以安装 `pypdf` 后重跑：

```bash
python3 -m pip install pypdf
python3 bbc_6min_downloader.py --limit 10
```

## 注意

- 请只用于个人学习，不要批量再分发 BBC 的音频或文本。
- 默认每次请求间隔 `1.5` 秒，避免对网站造成压力。
- BBC 页面结构可能变化；如果后续 transcript 找不到，通常需要更新页面解析逻辑。
