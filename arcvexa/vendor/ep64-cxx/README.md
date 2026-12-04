# EP64 离线工具链补包

这 6 个原始 Conda 包用于补齐绿区代理下载失败的 GCC 13.4.0 工具链依赖。
蓝区从 `manifest.json` 中记录的 conda-forge URL 下载，大小及 SHA256 均与发布清单一致；
绿区接收后再次校验，安装到本任务独立的 `.arcvexa/toolchains/gcc13`，不覆盖系统编译器。

包内保留上游许可证及元数据，原始来源及固定版本见同目录 `manifest.json`。
