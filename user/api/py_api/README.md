# py_api

Python 版 `c_api`，函数名与 C 版一致：

```python
from user.api import py_api
```

包含 5 个 init、5 个操作函数及对应的 param/runtime/handle dataclass。默认后端为 `sim`，通过 `sim_backend.py` 调用 `libsim_api.so`；`C_API_BACKEND=car` 切换到 `car_backend.py` 占位实现。错误码在 `errors.py`，数值与 `c_api.h` 一致。
