# Contributing to UniServe / 参与贡献

感谢你考虑为 UniServe 贡献代码。UniServe 是面向跨境电商卖家的开源智能客服系统，
当前处于阶段化建设中（见 README 路线图与 BLUEPRINT.md）。

## 开发环境 / Development setup

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --reload --port 8000
```

- 工作台：http://127.0.0.1:8000 （本地演示账号见 README，上线必须改密）
- 网页客服组件演示：http://127.0.0.1:8000/widget

## 提交前检查 / Before you submit

```bash
.venv/bin/pytest -q          # 全部测试必须通过
.venv/bin/python -m eval.run_eval   # 问答评测：忠实度应 ≥ 90%
```

- 不要为了让评测变好看而修改 `eval/cases.jsonl`；确需修改请在 PR 说明理由。
- 新功能请补冒烟测试（参考 `tests/`）。
- UI 改动遵循 `DESIGN.md` 的 token 与规范，不引入渐变/玻璃拟态/装饰性填充；
  提交前在 1440 / 768 / 390 三档宽度截图自查（存 `design/screenshots/`）。
- 密钥只走环境变量（见 `.env.example`），不要把真实密钥、数据库文件提交进仓库。
- 租户隔离是硬约束：所有业务查询必须带 `tenant_id`，跨租户访问返回 404。

## 贡献方向 / Good first areas

- 新渠道适配器（Shopify / WhatsApp / Amazon 官方 API）
- 本地 embedding 模型接入（替换 TF-IDF 向量层，接口见 `app/services/knowledge.py`）
- 评测集扩充（更多语种与品类）
- 界面无障碍与键盘导航完善

## 许可 / License

提交贡献即表示你同意以 Apache-2.0 许可发布你的贡献。
