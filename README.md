# 气象资料智能分析助手 LangGraph 版

这是气象资料智能分析助手的 LangGraph 版本。原项目依赖 Dify 编排 LLM 工作流；本版本把编排层迁移到本地 FastAPI + LangGraph，保留原有气象工具服务能力，并新增统一聊天入口 `POST /chat`。

## 架构

```text
用户 / API 调用
  -> FastAPI POST /chat
  -> LangGraph StateGraph
       -> 意图路由
       -> MICAPS/NetCDF 文件入库或预报评估
       -> 历史案例检索
       -> 报告上下文构建
       -> DeepSeek 生成中文回答
  -> 返回 answer + artifacts
```

原有工具接口仍然保留：

- `POST /parse_micaps`
- `POST /parse_nc`
- `POST /evaluate`
- `POST /files/ingest`
- `POST /evaluations`
- `POST /cases/search`
- `GET /sessions/{session_id}/memory`
- `POST /memory`
- `POST /reports/micaps`
- `POST /reports/nc`
- `POST /reports/evaluation`

## DeepSeek 配置

本项目默认从项目根目录 `.env` 读取配置；也可以通过 `METEO_LLM_ENV_FILE` 指定外部配置文件路径。真实 API key 不应提交到 Git 仓库。

```powershell
Copy-Item .env.example .env
```

兼容变量：

```text
SPARK_KEY=<DeepSeek API key>
SPARK_URL=https://api.deepseek.com
```

也支持：

```text
DEEPSEEK_API_KEY=<DeepSeek API key>
DEEPSEEK_BASE_URL=https://api.deepseek.com
METEO_LLM_MODEL=deepseek-v4-flash
```

默认模型是 `deepseek-v4-flash`。即使旧 `.env` 里写着 `SPARK_MODEL=deepseek-chat`，本项目也默认使用 `deepseek-v4-flash`，避免 `deepseek-chat` 后续弃用带来的迁移问题。

## 安装依赖

```powershell
python -m pip install -r requirements.txt
```

## 启动

```powershell
python -m uvicorn meteo_api.main:app --host 0.0.0.0 --port 8020
```

接口文档：

```text
http://127.0.0.1:8020/docs
```

健康检查：

```text
http://127.0.0.1:8020/health
```

## /chat 示例

### MICAPS 文件分析

```json
{
  "message": "请分析这个 MICAPS 降水格点文件并生成简报",
  "session_id": "demo-session",
  "user_id": "demo-user",
  "path": "samples/24050208009.txt",
  "include_values": false
}
```

### 预报评估

```json
{
  "message": "请计算 MAE、RMSE、CORR、TS，并给出业务解释",
  "session_id": "eval-session",
  "user_id": "demo-user",
  "observed": [1, 2, 3],
  "forecast": [1.5, 2.5, 2.0],
  "metrics": ["mae", "rmse", "corr", "ts"],
  "threshold": 2
}
```

### 通用气象问答

```json
{
  "message": "请解释 MICAPS diamond 4 文件中 forecast_hour 的含义",
  "session_id": "qa-session"
}
```

响应结构：

```json
{
  "session_id": "demo-session",
  "route": "micaps",
  "answer": "...",
  "artifacts": {
    "parse_result_id": "...",
    "case_results": [],
    "report_id": "...",
    "llm_context": {}
  }
}
```

## 测试

建议使用纯 ASCII 临时目录，避免 Windows + netCDF4 在中文临时路径下写 `.nc` 文件失败：

```powershell
python -m pytest tests -q --basetemp C:\Users\Public\meteo_pytest_langgraph -p no:cacheprovider
```
