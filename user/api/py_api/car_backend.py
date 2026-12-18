from . import errors


def _unsupported(*args, **kwargs):
    return errors.ERR_NOT_SUPPORTED


c_api_motor_init = _unsupported
c_api_servo_init = _unsupported
c_api_imu_init = _unsupported
c_api_fb_init = _unsupported
c_api_processed_init = _unsupported
c_api_telemetry_init = _unsupported
c_api_set_motorspeed = _unsupported
c_api_set_servo = _unsupported
c_api_get_imu = _unsupported
c_api_get_fb = _unsupported
c_api_get_telemetry = _unsupported
c_api_send_processed = _unsupported
