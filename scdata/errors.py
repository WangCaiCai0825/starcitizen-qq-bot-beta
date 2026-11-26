class DataSourceError(Exception):
    """外部数据源请求失败。消息会直接展示给群友，保持简短的中文。"""

    def __init__(self, source: str, detail: str = ""):
        self.source = source
        self.detail = detail
        super().__init__(f"{source} 暂时无法访问" + (f"（{detail}）" if detail else ""))
