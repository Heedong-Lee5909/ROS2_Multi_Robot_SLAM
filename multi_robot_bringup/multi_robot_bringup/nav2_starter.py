#!/usr/bin/env python3
"""Nav2 lifecycle starter (2026-11-25 rewrite).

Humble lifecycle_manager gives up after a fixed 2 s get_state timeout with no
retry. This script brings the 7 Nav2 nodes of each robot up with long
timeouts and retries instead (launch uses autostart: False).

Run:  python3 -u -m multi_robot_bringup.nav2_starter tb3_0 tb3_1 tb3_2

Design: one rclpy node, all service clients created BEFORE the executor
starts, executor spins in a background thread, and every call is waited on by
polling future.done() (no reliance on done-callbacks).
"""
import sys
import threading
import time

import rclpy
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from lifecycle_msgs.msg import Transition
from lifecycle_msgs.srv import ChangeState, GetState

NODES = ['controller_server', 'smoother_server', 'planner_server',
         'behavior_server', 'bt_navigator', 'waypoint_follower',
         'velocity_smoother']

UNCONFIGURED, INACTIVE, ACTIVE, FINALIZED = 1, 2, 3, 4
GET_TIMEOUT = 30.0        # s, get_state call
CONFIGURE_TIMEOUT = 300.0  # s
ACTIVATE_TIMEOUT = 600.0   # s, costmaps wait for TF here
RETRY_PAUSE = 3.0          # s
NODE_DEADLINE = 1800.0     # s per node
SERVICE_WAIT = 900.0       # s per node
POLL = 0.1

T0 = time.monotonic()
_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(f'[{time.strftime("%H:%M:%S")} +{time.monotonic() - T0:5.0f}s] {msg}',
              flush=True)


def call(client, req, timeout):
    """Send request, poll until done. Returns response or None on timeout."""
    fut = client.call_async(req)
    t = time.monotonic()
    while not fut.done():
        if time.monotonic() - t > timeout:
            try:
                client.remove_pending_request(fut)
            except Exception:
                pass
            return None
        time.sleep(POLL)
    try:
        return fut.result()
    except Exception:
        return None


def get_state(gc):
    res = call(gc, GetState.Request(), GET_TIMEOUT)
    return None if res is None else res.current_state.id


def change_state(cc, transition_id, timeout):
    req = ChangeState.Request()
    req.transition.id = transition_id
    res = call(cc, req, timeout)
    return None if res is None else bool(res.success)


def wait_service(name, gc, cc):
    log(f'{name}: waiting for service')
    t = time.monotonic()
    while time.monotonic() - t < SERVICE_WAIT:
        if gc.wait_for_service(timeout_sec=30.0) and cc.wait_for_service(timeout_sec=30.0):
            log(f'{name}: service found, state check')
            return True
        log(f'{name}: still waiting for service ({time.monotonic() - t:.0f} s)')
    log(f'{name}: service not found')
    return False


def bring_up(name, gc, cc, get=get_state, change=change_state, sleep=time.sleep,
             clock=time.monotonic):
    """Drive one lifecycle node to ACTIVE. Returns True/False."""
    t0 = clock()
    while clock() - t0 < NODE_DEADLINE:
        st = get(gc)
        if st is None:
            log(f'{name}: get_state timeout, retry')
            sleep(RETRY_PAUSE)
            continue
        if st == ACTIVE:
            log(f'{name}: ACTIVE ({clock() - t0:.0f} s)')
            return True
        if st == FINALIZED:
            log(f'{name}: FINALIZED, give up')
            return False
        if st == UNCONFIGURED:
            log(f'{name}: configure')
            ok = change(cc, Transition.TRANSITION_CONFIGURE, CONFIGURE_TIMEOUT)
        elif st == INACTIVE:
            log(f'{name}: activate')
            ok = change(cc, Transition.TRANSITION_ACTIVATE, ACTIVATE_TIMEOUT)
        else:  # transitional states 10..15
            sleep(RETRY_PAUSE)
            continue
        if ok is None:
            log(f'{name}: transition call timeout, recheck')
            sleep(RETRY_PAUSE)
        elif not ok:
            log(f'{name}: transition failed, retry')
            sleep(RETRY_PAUSE)
        # ok True: loop re-reads the state
    log(f'{name}: deadline {NODE_DEADLINE:.0f} s exceeded')
    return False


def robot_worker(ns, clients, results):
    done = 0
    for n in NODES:
        name = f'{ns}/{n}'
        gc, cc = clients[(ns, n)]
        ok = wait_service(name, gc, cc) and bring_up(name, gc, cc)
        results[name] = ok
        if not ok:
            log(f'{ns}: stop at {n}')
            break
        done += 1
    log(f'{ns}: {done}/{len(NODES)} active')


def main():
    robots = sys.argv[1:] or ['tb3_0', 'tb3_1', 'tb3_2']
    rclpy.init()
    node = Node('nav2_starter')
    cbg = ReentrantCallbackGroup()
    clients = {}
    for ns in robots:
        for n in NODES:
            base = f'/{ns}/{n}'
            clients[(ns, n)] = (
                node.create_client(GetState, base + '/get_state', callback_group=cbg),
                node.create_client(ChangeState, base + '/change_state', callback_group=cbg))
    node.create_timer(0.2, lambda: None, callback_group=cbg)

    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    spin = threading.Thread(target=executor.spin, daemon=True)
    spin.start()
    log(f'started: {robots}, {len(clients)} nodes')

    results = {}
    threads = [threading.Thread(target=robot_worker, args=(ns, clients, results))
               for ns in robots]
    for t in threads:
        t.start()
    try:
        for t in threads:
            t.join()
    except KeyboardInterrupt:
        log('interrupted')
        rc = 130
    else:
        failed = [k for k in (f'{ns}/{n}' for ns in robots for n in NODES)
                  if not results.get(k)]
        if failed:
            log(f'NAV2 STARTER: FAILED {failed}')
            rc = 1
        else:
            log(f'NAV2 STARTER: ALL {len(clients)} ACTIVE')
            rc = 0
    executor.shutdown()
    node.destroy_node()
    rclpy.try_shutdown()
    sys.exit(rc)


if __name__ == '__main__':
    main()
