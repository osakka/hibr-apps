#!/usr/bin/env ruby
# The Blit Keyboard pane's real callbacks against Blit: only keyboards are
# offered, repeat shows only for a keyboard that repeats, and repeat, the
# lock lamps at start and the modifier roles are staged and saved per
# keyboard through the shared settings draft.
require 'tmpdir'
require 'open3'
require 'socket'
require 'timeout'
require 'json'
require 'net/http'
ROOT=File.expand_path('..',__dir__)
BLIT=ENV.fetch('BLIT_ROOT',File.expand_path('../../hw-manager',__dir__))
# Since hibr 0.99.560 the pane is read by a real desktop and run in its own
# process, driven through the Control Panel window
# (tests/blit_keyboard_hosted.py, on Hibr's own tests/screen.py; HIBR_BIN,
# HIBR_MODPATH, HIBR_DESKTOP and HIBR_TREE as tests/blit_panel_gate.rb says).
require File.join(BLIT,'tools/tests/gate_server')
PORT=Integer(ENV.fetch('BLIT_KEYBOARD_GATE_PORT','19521'))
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

Dir.mktmpdir('blit-keyboard') do |root|
  input=File.join(root,'input');Dir.mkdir(input)
  devices=[
    ['Gate Keyboard','keyboard','keys,repeat',"repeat=250,33\n"],
    ['Gate Mouse','pointer','rel-x,rel-y,buttons',''],
    ['Gate Keypad','keyboard','keys','']
  ]
  devices.each_with_index do |(name,kinds,caps,extra),i|
    File.write(File.join(input,"event#{i}"),'')
    File.write(File.join(input,"event#{i}.identity"),"bustype=3\nvendor=05ac\nproduct=025#{i}\nversion=0100\nphys=usb-0000:00:14.0-#{i}/input0\nname=#{name}\nkinds=#{kinds}\ncapabilities=#{caps}\n#{extra}")
  end
  env={**gate_display_env,'BLIT_LOGIN_AUTOSTART'=>'0',
       'BLIT_SETTINGS_PATH'=>File.join(root,'settings.json'),'BLIT_INPUT_ROOT'=>input,
       'BLIT_PSF_FONT'=>File.join(BLIT,'assets/fonts/Blit-Terminus16.psf')}
  pid=spawn(env,ENV.fetch('BLIT_GATE_BINARY',File.join(BLIT,'build/blit/blit-server')),PORT.to_s,out:File.join(root,'server.log'),err:[:child,:out])
  begin
    Timeout.timeout(10){loop{begin;s=TCPSocket.new('127.0.0.1',PORT);s.close;break;rescue Errno::ECONNREFUSED;sleep 0.05;end}}
    Timeout.timeout(10) do
      loop do
        list=JSON.parse(Net::HTTP.get(URI("http://127.0.0.1:#{PORT}/v1/input/devices")))['devices']
        break if list.length==3
        sleep 0.05
      end
    end
    # The pane, hosted as Hibr hosts it since 0.99.560 (ADR 0050) and worked
    # through the Control Panel window: tests/blit_keyboard_hosted.py.
    out,status=hosted({'BLIT_GATE_URL'=>"http://127.0.0.1:#{PORT}"},File.join(__dir__,'blit_keyboard_hosted.py'))
    checks=out[/^BLIT_KEYBOARD_HOSTED_CHECKS (\d+)$/,1]
    abort("keyboard hosted checks failed #{status}:\n#{out[-60000..]||out}\n#{File.read(File.join(root,'server.log'))[-3000..]}") unless status.success? && checks
    puts "BLIT_KEYBOARD_CALLBACK_PASS hosted=dt_regload+own_process driven=keys+clicks checks=#{checks} " \
         'keyboards_only=2 repeat=staged+steps+end_2000 lamps=unset_then_off_on roles=control+super_alt ' \
         'staged=not_sent save=saved+not_refused keypad=no_repeat+unset live=arabic_phonetic_added+in_use ' \
         'outside_switch=kept_on_save remove=live shell_errors=none held_late=none'
  ensure
    Process.kill('TERM',pid) rescue nil
    Process.wait(pid) rescue nil
  end
end
