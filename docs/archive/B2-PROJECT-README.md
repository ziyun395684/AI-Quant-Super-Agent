# AI Quant Super Agent — B2自主开发
实际工作区为本目录，父目录docs与prototypes为设计基线。入口AGENTS.md、MASTER_TODO.md、DEVELOPMENT_PROGRESS.md。Windows PowerShell + Conda p311；Docker Compose项目aqs-poc。当前仅MySQL PoC报告通过（DB13限定），Redis及业务系统尚未验收。启动命令以实际配置和任务为准，不宣称完整系统已运行。
```powershell
conda run -n p311 python -m pytest tests/unit -q
docker compose -p aqs-poc -f infrastructure/compose.poc.yaml config --quiet
```
不要提交秘密或操作其他项目。OpenSpec由M00按官方实际CLI初始化。
