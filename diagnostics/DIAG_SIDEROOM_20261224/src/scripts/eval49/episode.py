"""Single container, one request and one Start."""
import os
import subprocess
import shutil
from pathlib import Path
import time
import rclpy
from rclpy.utilities import get_rmw_implementation_identifier
from contracts import DOC,read,require,validate_request,METHODS as SPECS
from runtime import E,Processes,benchmark,collectors,pose_gate,guards,save,trace
from adapters import METHODS
from response import lifecycle


def main():
    r = read(E/'request.json')
    shutil.copyfile(E/'request.json',E/'episode_request.json')
    cfg = validate_request(r)
    lock = read(DOC/'v647/release.json')
    a,x = (('3ddaef61fe51986ed3ae5f58af3bc4f7102c25a1','4f3ef6f4c329c3103f03750f5b693da1f17d2ed7')
           if SPECS[r["method"]]["deployment"]=="original" else (lock['algorithm'],lock['explorer']))
    manifest = guards.validate_manifest(Path('/validation')/'deployment_manifest.json',a,x)
    actual = get_rmw_implementation_identifier()
    trace('ENV',actual_rmw=actual,configured_rmw='default',algorithm=a,explorer=x)
    require(actual=='rmw_fastrtps_cpp','RMW')
    stack = Processes()
    try:
        trace("COLD_BOOT")
        benchmark(stack,r,cfg)
        trace("READY_STACK")
        rclpy.init()
        os.environ.update(TAG_CH2_ALGORITHM_RUNTIME_SHA=a,TAG_CH2_EXPLORER_RUNTIME_SHA=x)
        collectors(stack,r['episode_id'],a)
        adapter = METHODS[r['method']](stack,r)
        adapter.prepare(manifest)
        pose_gate(r,cfg,a)
        trace("READINESS_RPC",warnings=lifecycle(E))
        adapter.gate()
        try:
            trace('START_ATTEMPT')
            adapter.running = True
            try:
                reason = adapter.run()
            except ValueError as err:
                if str(err) not in ("WALL_TIMEOUT","RETURN_FAILED","NAV_SUBMISSION_LIMIT"):
                    raise
                reason = str(err)
            trace('END',reason=reason)
        finally:
            adapter.stopping = True
            adapter.deadline = time.monotonic()+30
            adapter.stop()
            trace('STOP_CONFIRMED')
        adapter.wait(adapter.idle,5)
        save('actions.json',adapter.goals)
        adapter.node.destroy_node()
        stack.check()
        trace("FINAL_RPC",warnings=lifecycle(E))
    except (TimeoutError, ValueError, subprocess.SubprocessError) as exc:
        trace("EXCEPTION",error=type(exc).__name__,message=str(exc)[:500])
        raise
    finally:
        if rclpy.ok():
            rclpy.shutdown()
        stack.close()
    save('result.json',dict(reason=reason,episode_id=r['episode_id']))


if __name__=='__main__':
    main()
