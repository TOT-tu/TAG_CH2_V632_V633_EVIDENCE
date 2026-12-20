import rclpy,json
from rcl_interfaces.srv import GetParameters
rclpy.init()
node=rclpy.create_node('v633c_readonly_mode')
c=node.create_client(GetParameters,'/frontier_explorer/get_parameters')
assert c.wait_for_service(timeout_sec=6)
names=['tag_ch2_decision_mode','tag_ch2_selection_strategy','mrtsp_solver','tag_ch2_candidate_export_enabled','tag_ch2_legacy_decision_path_enabled','tag_ch2_baseline_fallback_enabled']
f=c.call_async(GetParameters.Request(names=names))
rclpy.spin_until_future_complete(node,f,timeout_sec=5)
print(json.dumps({k:(v.string_value if v.type==4 else v.bool_value if v.type==1 else None) for k,v in zip(names,f.result().values)}))
node.destroy_node()
rclpy.shutdown()
