def room(pts,start,returned):
    sign,lo,hi=(-1,-5.565,-3.435) if start=='SR_LL' else (1,3.06,5.94)
    exit_t=back=None
    begin=None
    last=None
    for p in pts:
        t=p['sim_time_s'];y=sign*p['world_est_y'];x=p['world_est_x']
        inside=2.1<y<6.44 and lo<x<hi
        if (last is not None and t-last>.3):begin=None
        last=t
        if exit_t is None:
            if -1.9<y<1.9:
                if begin is None:begin=t
                if t-begin>=.3:exit_t=begin;begin=None
            else:begin=None
        elif inside:
            if begin is None:begin=t
            if t-begin>=.3:back=begin
        else:begin=None;back=None
    return dict(exited_room=exit_t is not None,exit_sim_s=exit_t,returned=returned,final_inside=inside,returned_to_room=bool(returned and inside),reentered_after_exit=bool(returned and back is not None),last_entry_sim_s=back,final_x=x,final_y=p['world_est_y'])
