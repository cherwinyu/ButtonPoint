# ButtonPoint Windows 候选构建入口

P12 实现了独立 Windows 运行目录的构建入口。它与原上游安装器和私库便携入口分别维护，后两者的安全条件沿用现有规则。运行前需要经过审查的公开源树、确切的干净提交、Windows x64 Python 3.12 与锁定开发依赖。源码标记必须出现在唯一的 Git 根提交。脚本不会主动下载第三方包。

```powershell
.\apps\windows\rc003\build\build-buttonpoint-candidate.ps1 -SourceCommit <full-sha> -PythonExecutable <python.exe>
```

默认只核对源码及解释器。如本轮已获准制作候选，且发布准备、对应源码和第三方许可门槛满足，传入 `-Build`。先用固定入口另行准备官方 Frida Gadget。脚本运行完整 Windows 源码测试及 Cython 原生 stage 测试，并检查各自完整退出日志；在两个门禁都通过后冻结程序，实际验证 native stage、产品 EXE 元信息和三项非交互 smoke。

构建缓存为 `apps/windows/rc003/.build/buttonpoint-candidate-<id>/`。独立缓存保留失败日志。仅在执行完门禁、产物核对和源码复核后写入 `buttonpoint-candidate.json`，记录提交、树、版本、unsigned 状态、运行时目录摘要及两份 EXE 的 SHA-256。桌面安装、签名、打包下载物、驱动操作和公开发布分别按对应门槛执行。该入口当前只产生 Windows 运行目录。默认不从可选驱动缓存引入 WinUHid、VB-CABLE 或 Interception 二进制，待来源及正式构件范围明确后另做扩展。

首次部署和升级验收单列。按[开发构建说明](public-build.md)准备依赖并保留同源构建回执。
