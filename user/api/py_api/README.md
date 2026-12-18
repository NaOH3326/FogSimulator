# py_api

Python 版 `c_api` 接口，函数名与 C 版一一对应：

```python
from user.api import py_api
```

包含 6 个 init 和 6 个操作函数，以及对应的 param/runtime/handle dataclass（包括 `c_api_telemetry_init` / `c_api_get_telemetry`）。默认后端为 `sim`，通过 `user/api/py_api/sim_backend.py` 调用 `libsim_api.so`；设置 `C_API_BACKEND=car` 可切换到 `car_backend.py` 占位实现。

错误码定义在 `errors.py`，数值与 `c_api.h` 中的 `err_code_t` 一致。
