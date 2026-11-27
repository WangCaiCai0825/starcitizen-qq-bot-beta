# 图片素材

这些是可选的本地素材。公开版使用内置卡片装饰；需要自定义时，可将自有或获授权的图片放入本目录并重启机器人。头像、舰队徽标和星蝶也支持项目根目录下的 PNG 模板素材，路径见[部署说明](../../README.md#图片素材)。

| 文件名 | 用在哪 |
|---|---|
| `persona.jpg` | 帮助卡片右侧的角色立绘（竖图） |
| `persona_avatar.jpg` | 卡片顶部机器人名字旁的小头像（方图） |
| `chibi_<心情>.png` | 表情卡片上的 Q 版小人，心情有 `o7 30k claim qt elevator medbed welcome think angry cry shock smug sleepy`（透明背景 PNG） |
| `butterfly_1.png` ～ `butterfly_3.png` | 卡片标题区的装饰蝴蝶（透明背景 PNG）；没有时用内置的剪影 |
| `sticker_<名字>.jpg` | 梗词直接回的表情图，在 `data/social.yaml` 的 `keywords` 里用 `stickers: [名字]` 引用 |
