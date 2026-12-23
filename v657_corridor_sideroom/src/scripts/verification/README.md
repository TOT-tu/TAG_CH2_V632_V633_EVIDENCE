# TAG_CH2 阶段验收门禁

统一入口：

```bash
bash scripts/verification/verify_stage.sh --stage diag2_json_closeout
```

默认在仓库外的`/tmp/tag_ch2_verification/<stage>/<run-id>/`创建全新运行目录，并生成`verification_result.json`。可用`--output-dir`指定一个尚不存在的目录。

阶段清单位于`stages/`。每份清单声明构建类型、包、强制CTest、专项用例与生产证据文件断言、运行环境和内容指纹范围。新增阶段时增加JSON清单即可，不需要修改门禁主体；配置错误、测试未注册、未运行或失败、专项证据缺失/不符、`NDEBUG`或运行期间内容变化都会使门禁非零退出。

ROS阶段会在规定的Jazzy镜像中，以只读源码挂载和独立build/install/log目录重新构建当前工作区。CTest注册表来自`ctest --show-only=json-v1`，实际结果使用JUnit解析；专项用例还会解析本轮测试生成的结构化产物。Git工作区可以包含未提交的有效修改，但门禁开始和结束的受测内容指纹必须一致。

隔离门禁自测：

```bash
python3 scripts/verification/tests/run_gate_self_tests.py
```

该命令验证缺失测试、确定性失败、旧PASS不可复用及运行中源码变化阻断，不替代正式阶段的真实构建与CTest。
