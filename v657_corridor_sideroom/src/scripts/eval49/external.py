"""Adapters consume upstream selections without scoring or reordering."""
import math
import re
from pathlib import Path


class Selected(Exception):
    """Stop before upstream FollowWaypoints transport."""


class Selection:
    def get_logger(self):
        return self.logger

    def info_msg(self, msg):
        self.logger.info(msg)

    def setWaypoints(self, locations):
        if not locations or len(locations) != 1:
            raise ValueError("NO_VALID_LOCATION")
        raise Selected(locations[0])


def wfd(grid, pose, logger):
    from nav2_wfd.wavefront_frontier import OccupancyGrid2d, WaypointFollowerTest
    meta = grid.info
    q = meta.origin.orientation
    if (grid.header.frame_id != 'map' or not meta.width or not meta.height
            or len(grid.data) != meta.width * meta.height or 0 not in grid.data
            or not math.isfinite(meta.resolution) or meta.resolution <= 0
            or (q.x, q.y, q.z, abs(q.w)) != (0., 0., 0., 1.)
            or min(grid.data) < -1 or max(grid.data) > 100):
        raise ValueError("INVALID_GRID")
    ctx = Selection()
    ctx.currentPose, ctx.costmap, ctx.logger = pose, OccupancyGrid2d(grid), logger
    ctx.costmap.worldToMap(pose.position.x, pose.position.y)
    try:
        WaypointFollowerTest.moveToFrontiers(ctx)
    except Selected as chosen:
        xy = chosen.args[0]
        ctx.costmap.worldToMap(*xy)
        return xy
    return None


def me_command():
    return ['ros2', 'run', 'explore_lite', 'explore', '--ros-args',
            '--params-file', str(Path(__file__).with_name('me.yaml'))]


def me_status(log, started, cap=None):
    submitted = log.count('ME_SUBMIT ')
    accepted = re.findall(r'ME_ACCEPT (\S+)', log)
    finished = re.findall(r'ME_TERMINAL (\S+) (\d+)', log)
    ends = re.findall(r'ME_END (\w+)', log)
    if not started and (submitted or accepted or finished or ends or 'Exploration resuming' in log):
        raise ValueError("PRESTART_ACTION")
    if 'Goal was REJECTED' in log or '[ERROR]' in log or '[FATAL]' in log:
        raise ValueError("ME_ERROR")
    if len(set(accepted)) != len(accepted) or len(set(ends)) > 1:
        raise ValueError("ME_PROTOCOL")
    ids = [uid for uid, code in finished]
    if len(ids) != len(set(ids)) or any(code not in ('4','5','6') for _,code in finished):
        raise ValueError("ME_TERMINAL")
    if ends and ends[0] not in ('EMPTY_VALID','ALL_BLACKLISTED'):
        raise ValueError("ME_END")
    if cap is not None and submitted >= cap:
        raise ValueError('NAV_SUBMISSION_LIMIT')
    if not ends or 'ME_CANCEL_ACK 0' not in log:
        return None
    if submitted == 0:
        raise ValueError("ZERO_GOALS")
    if submitted != len(accepted) or sorted(ids) != sorted(accepted):
        return None
    return ends[0]

def me_evidence(log):
    """Validate protocol before classifying budget; allow late observer-only cancellation."""
    me_status(log,True)
    accepts=[v.replace('-','').lower() for v in re.findall(r'ME_ACCEPT (\S+)',log)]
    finished=[(u.replace('-','').lower(),int(c)) for u,c in re.findall(r'ME_TERMINAL (\S+) (\d+)',log)]
    if len(set(accepts))!=len(accepts) or len(dict(finished))!=len(finished):
        raise ValueError('ME_PROTOCOL')
    return accepts,dict(finished),re.findall(r'ME_END (\w+)',log)
