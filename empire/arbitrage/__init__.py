"""V4.0 全品类热点-套利自动化引擎。

核心模块:
  - category_graph: 品类知识图谱 (初始品类树 + 套利模式元数据)
  - hotspot_engine: 热点检测引擎 (异常检测/跨平台共振/事件日历)
  - strategy_matcher: 策略匹配器 (决策树 + 利润风险评估 + 行动方案生成)
  - action_executor: 通用交易动作库 (监控/上架/调价/内容生成/通知)
  - xianyu_adapter: 闲鱼平台适配器 (真实上架/价格采集/订单同步)
  - inventory_manager: 库存管理 (进销存/动态定价/清仓止损)
"""
