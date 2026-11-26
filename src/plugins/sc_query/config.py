from pydantic import BaseModel


class Config(BaseModel):
    # 是否响应「黑弯刀在哪买」这类不带 / 的问法
    sc_natural_query: bool = True
