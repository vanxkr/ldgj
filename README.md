# 娄底公交实时看板

FastAPI + Leaflet + 高德瓦片实现的实时公交查询页面。

## 环境变量

| 变量 | 必填 | 说明 |
| :--- | :--- | :--- |
| `SESSION_ID` | ✅ | 上游会话 ID，从 H5 抓包获取 |
| `PORT` | 否 | 监听端口，Railway 自动注入，默认 `12346` |
| `HOST` | 否 | 监听地址，默认 `0.0.0.0` |
| `USER_ID` | 否 | 默认 `33554778` |

## 本地运行

```bash
pip install -r requirements.txt
SESSION_ID=你的session_id python app.py
