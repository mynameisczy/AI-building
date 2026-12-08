# AI-building · 项目总仓库

我用 Claude 做的项目都放在这里，**每个项目一个子文件夹**，各自带独立的 README。

## 项目目录

| 项目 | 说明 | 位置 |
| --- | --- | --- |
| AI 翻译助手 | Chrome 插件：整页双语翻译 / 划词翻译 / 网页总结，兼容 OpenAI 协议 | [`ai-translate-extension/`](./ai-translate-extension) |
| 个人主页 | 单页个人介绍网页 | [`index.html`](./index.html) |

## 约定

- 新项目：在根目录新建一个文件夹（小写英文、短横线连接，如 `my-new-app/`），里面放该项目的全部代码和一份 `README.md`。
- 新增项目后，在上面的「项目目录」表格里加一行。
- 各项目的依赖、构建产物不提交（见根目录与项目内的 `.gitignore`）。
- 改动在 `claude/xxx` 分支上进行，确认后再合并到 `master`。
