"""Exercise browser event races without connecting any GPIO hardware."""

from pathlib import Path
import shutil
import subprocess

from jinja2 import Environment
import pytest


def test_hold_release_heartbeat_and_late_response():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js required for browser-event logic test")
    path = Path(__file__).resolve().parents[1] / "stepper_web.html"
    html = Environment().from_string(path.read_text(encoding="utf-8")).render(
        client_id="test-page", csrf_token="test-csrf",
        url_for=lambda endpoint, **kwargs: "/static/" + kwargs["filename"])
    script = html.split("<script>", 1)[1].split("</script>", 1)[0]
    harness = r"""
const vm = require('vm');
const assert = require('assert/strict');
function element(direction) {
  const listeners = {};
  return {
    dataset:{direction}, classList:{add(){},remove(){}}, textContent:'',
    setPointerCapture(){}, setAttribute(){}, addEventListener(name, callback) {
      (listeners[name] ||= []).push(callback);
    },
    fire(name, data = {}) {
      for (const cb of listeners[name] || []) cb({button:0,pointerId:1,preventDefault(){},...data});
    }
  };
}
const forward = element('forward'), reverse = element('reverse');
const ids = Object.fromEntries(['trigger','triggerLatch','triggerStatus','status','stop','back','saveSpeed','stepSpeed','speedStatus'].map(id=>[id,element()]));
const form = element(), win = element(), doc = element();
doc.hidden = false;
doc.getElementById = id => ids[id];
doc.querySelectorAll = () => [forward,reverse];
doc.querySelector = () => form;
let timerId = 0;
const timers = new Map(), requests = [], beacons = [];
const context = {document:doc,window:win,AbortController,URLSearchParams,
  navigator:{sendBeacon:(url,body)=>beacons.push({url,body})},
  setTimeout:(fn,delay)=>{timers.set(++timerId,{fn,delay}); return timerId;},
  clearTimeout:id=>timers.delete(id),
  fetch:(url,options)=>new Promise(resolve=>requests.push({url,body:JSON.parse(options.body),resolve}))
};
vm.runInNewContext(SOURCE,context);
function finish(request) {
  request.resolve({ok:true,json:async()=>({success:true,pulse_hz:400})});
}
const flush = () => new Promise(resolve=>setImmediate(resolve));
(async()=>{
  // Release before the initial request finishes: no late response may renew it.
  ids.trigger.fire('pointerdown');
  assert.equal(requests[0].url,'/stepper/trigger');
  assert.equal(requests[0].body.active,true);
  ids.trigger.fire('pointerup');
  assert.equal(requests[1].body.active,false);
  assert.ok(requests[1].body.sequence > requests[0].body.sequence);
  finish(requests[0]); finish(requests[1]); await flush();
  assert.equal([...timers.values()].filter(t=>t.delay===150).length,0);

  // A held key renews the lease, and releasing it explicitly switches off.
  ids.trigger.fire('keydown',{key:' ',repeat:false});
  finish(requests[2]); await flush();
  const heartbeat = [...timers].find(([,t])=>t.delay===150);
  assert.ok(heartbeat);
  timers.delete(heartbeat[0]); heartbeat[1].fn();
  assert.equal(requests[3].body.renew,true);
  ids.trigger.fire('keyup',{key:' '});
  assert.equal(requests[4].body.active,false);
  finish(requests[3]); finish(requests[4]); await flush();

  // Motor direction and pointer cancellation go through the motor endpoint.
  reverse.fire('pointerdown');
  assert.equal(requests[5].body.direction,'reverse');
  reverse.fire('pointercancel');
  assert.equal(requests[6].body.direction,'stop');
  finish(requests[5]); finish(requests[6]); await flush();

  // Hiding the page sends ordered OFF beacons for both independent outputs.
  forward.fire('pointerdown'); ids.trigger.fire('pointerdown');
  doc.hidden = true; doc.fire('visibilitychange');
  assert.equal(beacons.length,2);
  assert.equal(beacons[0].body.get('direction'),'stop');
  assert.equal(beacons[1].body.get('active'),'false');
  assert.equal(beacons[1].body.get('csrf_token'),'test-csrf');
  finish(requests[7]); finish(requests[8]); await flush();
  assert.equal([...timers.values()].filter(t=>t.delay===150).length,0);
  // Latched click survives pointer release and renews; next click switches off.
  doc.hidden = false;
  const base = requests.length;
  ids.triggerLatch.fire('click');
  assert.equal(requests[base].body.active,true);
  ids.triggerLatch.fire('pointerup');
  assert.equal(requests.length,base+1);
  finish(requests[base]); await flush();
  const latchHeartbeat = [...timers].find(([,t])=>t.delay===150);
  assert.ok(latchHeartbeat);
  timers.delete(latchHeartbeat[0]); latchHeartbeat[1].fn();
  assert.equal(requests[base+1].body.renew,true);
  ids.triggerLatch.fire('click');
  assert.equal(requests[base+2].body.active,false);
  finish(requests[base+1]); finish(requests[base+2]); await flush();
  assert.equal([...timers.values()].filter(t=>t.delay===150).length,0);
  // A focus loss cancels the latch; delayed successful ON cannot resurrect it.
  ids.triggerLatch.fire('click');
  const late = requests[requests.length-1];
  win.fire('blur');
  assert.equal(requests[requests.length-1].body.active,false);
  finish(late); await flush();
  assert.equal([...timers.values()].filter(t=>t.delay===150).length,0);
})().catch(error=>{console.error(error);process.exitCode=1;});
"""
    import json
    result = subprocess.run(
        [node, "-e", "const SOURCE=" + json.dumps(script) + ";\n" + harness],
        capture_output=True, text=True, encoding="utf-8", timeout=10,
    )
    assert result.returncode == 0, result.stderr
