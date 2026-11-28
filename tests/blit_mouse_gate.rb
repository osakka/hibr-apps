#!/usr/bin/env ruby
# Actual native callbacks against Blit; mixed-kind devices are not ignored.
# Since hibr 0.99.560 the pane is read by a real desktop and run in its own
# process, driven through the Control Panel window (tests/blit_mouse_hosted.py,
# on Hibr's own tests/screen.py; HIBR_BIN, HIBR_MODPATH, HIBR_DESKTOP and
# HIBR_TREE as tests/blit_panel_gate.rb says).
require 'tmpdir'
require 'open3'
require 'socket'
require 'timeout'
require 'json'
require 'net/http'
ROOT=File.expand_path('..',__dir__)
BLIT=ENV.fetch('BLIT_ROOT',File.expand_path('../../hw-manager',__dir__))
# Blit's own mocked display (native KMS on its DRM mock; ADR 0184).
require File.join(BLIT,'tools/tests/gate_server')
PORT=Integer(ENV.fetch('BLIT_MOUSE_GATE_PORT','19520'))
# The hosted driver, run as a child this gate answers for: its output, and
# its status. However the gate ends -- the driver done, a failure, or a
# SIGTERM to the gate -- the driver is ended first (TERM, which its own
# exit turns into a sweep of every scratch file it made; KILL after 20 s),
# so no desktop, pane process or file of it outlives the gate.
def hosted(env,script)
  out=+''
  Open3.popen2e(env,'python3','-u','-B',script) do |i,o,t|
    i.close
    begin
      out << o.read
    ensure
      if t.alive?
        Process.kill('TERM',t.pid) rescue nil
        begin
          Timeout.timeout(20){t.join}
        rescue Timeout::Error
          Process.kill('KILL',t.pid) rescue nil
          t.join
        end
      end
    end
    return [out,t.value]
  end
end

Dir.mktmpdir('blit-mouse') do |root|
  input=File.join(root,'input');Dir.mkdir(input)
  2.times do |i|
    File.write(File.join(input,"event#{i}"),'')
    File.write(File.join(input,"event#{i}.identity"),"bustype=3\nvendor=046d\nproduct=c52#{i}\nversion=0111\nphys=usb-0000:00:14.0-#{i}/input0\nname=Pointer #{i}\nkinds=#{i==0 ? 'keyboard,pointer' : 'pointer'}\ncapabilities=rel-x,rel-y,buttons,keys#{i==1 ? ',touchpad' : ''}\n")
  end
  env={**gate_display_env,'BLIT_LOGIN_AUTOSTART'=>'0',
       'BLIT_SETTINGS_PATH'=>File.join(root,'settings.json'),'BLIT_INPUT_ROOT'=>input,
       'BLIT_PSF_FONT'=>File.join(BLIT,'assets/fonts/Blit-Terminus16.psf')}
  pid=spawn(env,ENV.fetch('BLIT_GATE_BINARY',File.join(BLIT,'build/blit/blit-server')),PORT.to_s,out:File.join(root,'server.log'),err:[:child,:out])
  begin
    Timeout.timeout(10){loop{begin;s=TCPSocket.new('127.0.0.1',PORT);s.close;break;rescue Errno::ECONNREFUSED;sleep 0.05;end}}
    Timeout.timeout(10) do
      loop do
        devices=JSON.parse(Net::HTTP.get(URI("http://127.0.0.1:#{PORT}/v1/input/devices")))['devices']
        break if devices.length==2
        sleep 0.05
      end
    end
    # The pane, hosted as Hibr hosts it since 0.99.560 (ADR 0050) and worked
    # through the Control Panel window: tests/blit_mouse_hosted.py.
    out,status=hosted({'BLIT_GATE_URL'=>"http://127.0.0.1:#{PORT}"},File.join(__dir__,'blit_mouse_hosted.py'))
    checks=out[/^BLIT_MOUSE_HOSTED_CHECKS (\d+)$/,1]
    abort("mouse hosted checks failed #{status}:\n#{out[-60000..]||out}\n#{File.read(File.join(root,'server.log'))[-3000..]}") unless status.success? && checks
    puts "BLIT_MOUSE_CALLBACK_PASS hosted=dt_regload+own_process driven=keys+clicks checks=#{checks} " \
         'mixed_device=pointer choice=exact+list_only device=chosen+stepped staged=not_sent save=pointer+device ' \
         'other_device=untouched tap=touchpad_only+saved tapdrag_dwt=saved shake=steps+end_256+shrink+off_hides ' \
         'busy=steps+end_10000+off_keeps_spin style=words+spokes shell_errors=none held_late=none'
  ensure
    Process.kill('TERM',pid) rescue nil
    Process.wait(pid) rescue nil
  end
end
