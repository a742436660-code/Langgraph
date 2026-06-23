

payload 不是固定某一种东西，它只是一个常用变量名，意思是：
这次请求携带的数据

| 代码                                       | payload 代表什么 |
| ---------------------------------------- | ----------- |
| `payload: ChatPayload`                   | 聊天请求的数据     |
| `payload: EvaluatePayload`               | 评估指标请求的数据   |
| `payload: EvaluationCreatePayload`       | 评估并保存的数据    |
| `payload: MemoryWritePayload`            | 写入记忆的数据     |
| `payload: CaseSearchPayload`             | 案例搜索的数据     |
| `payload: ReportContextPayload`          | 构建报告上下文的数据  |
| `_extract_payload(request, FilePayload)` | 文件解析相关参数    |



PARSE_MICAPS_OPENAPI_EXTRA = {...} 
PARSE_NC_OPENAPI_EXTRA = {...} 
FILES_INGEST_OPENAPI_EXTRA = {...}

不是用户真正发送的请求体。
它们是：给 Swagger / OpenAPI 文档看的“请求体说明配置”
这些接口支持哪些请求格式、每种格式里面可以传哪些字段。




graph.invoke(...) 的作用一句话就是：
运行一次已经编译好的 LangGraph 流程，并返回最终 state。
也就是：把输入 state 丢进图里，让图从 START 一步步跑到 END。