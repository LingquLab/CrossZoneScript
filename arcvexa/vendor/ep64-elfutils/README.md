# elfutils 编译及运行依赖

这些 conda-forge 原始包由 micromamba 针对 Linux aarch64、GCC 13.4.0、glibc 2.28
解析得到；与已有 GCC 工具链的 19 个包完全一致，新增 elfutils 0.192 及其依赖。
固定 URL、版本、大小、发布 SHA256 见 `manifest.json`，包内保留上游许可证。

所有文件下载后核对发布校验值，绿区再次校验后，仅离线安装到本任务的独立工具链目录。
