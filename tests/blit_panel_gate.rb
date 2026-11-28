#!/usr/bin/env ruby
# Actual Hibr callbacks and bounded worker against the actual Blit API.
#
# Since hibr 0.99.560 (ADR 0050) a pane is read by the desktop and runs in a
# process of its own, so it is hosted here as Hibr hosts it: a real desktop
# on a pty (Hibr's own tests/screen.py), the pane files registered by being
# read, worked through the Control Panel window with keys and clicks, and
# checked by what the window shows and what Blit records
# (tests/blit_panel_hosted.py). This file starts the Blit it runs against.
#
#   BLIT_ROOT                 the Blit tree (default ../../hw-manager)
#   BLIT_GATE_BINARY          its blit-server (default BLIT_ROOT/build/blit/blit-server)
#   HIBR_BIN, HIBR_MODPATH,   which Hibr hosts the pane: a tree's build/hibr,
#   HIBR_DESKTOP              build/mods and programs/desktop (default the
#                             installed one); HIBR_TREE, the tree whose
#                             tests/screen.py drives it (default beside
#                             HIBR_DESKTOP)
require 'tmpdir'
require 'open3'
require 'timeout'
require 'socket'
BLIT=ENV.fetch('BLIT_ROOT',File.expand_path('../../hw-manager',__dir__))
# Blit's own mocked display (native KMS on its DRM mock; ADR 0184).
require File.join(BLIT,'tools/tests/gate_server')
BINARY=ENV.fetch('BLIT_GATE_BINARY',File.join(BLIT,'build/blit/blit-server'))
PORT=Integer(ENV.fetch('BLIT_PANEL_GATE_PORT','19495'))
TOKEN='panel-test-token'
abort('panel gate port occupied') unless begin s=TCPServer.new('127.0.0.1',PORT);s.close;true;rescue Errno::EADDRINUSE;false;end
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

Dir.mktmpdir('blit-panel') do |root|
  Dir.mkdir(File.join(root,'input'))
  log=File.join(root,'server.log')
  env={**gate_display_env,'BLIT_LOGIN_AUTOSTART'=>'0','BLIT_PANE_LAYOUT'=>'1x2',
       'BLIT_PSF_FONT'=>File.join(BLIT,'assets/fonts/Blit-Terminus16.psf'),
       # The fonts of the Blit tree under test (its Arabic word face among them).
       'BLIT_FONT_ROOT'=>File.join(BLIT,'assets/fonts'),
       'BLIT_SETTINGS_PATH'=>File.join(root,'settings.json'),'BLIT_INPUT_ROOT'=>File.join(root,'input'),
       'BLIT_AUTH_TOKEN'=>TOKEN}
  pid=spawn(env,BINARY,PORT.to_s,out:log,err:[:child,:out])
  begin
    Timeout.timeout(10) do
      loop do
        begin
          TCPSocket.new('127.0.0.1',PORT).close;break
        rescue Errno::ECONNREFUSED
          sleep 0.05
        end
      end
    end
    # The folder Blit's settings.json is in: made read-only once, so a save
    # Blit cannot write is seen (HTTP 503).
    out,st=hosted({'BLIT_GATE_URL'=>"http://127.0.0.1:#{PORT}",'BLIT_GATE_TOKEN'=>TOKEN,
                            'BLIT_GATE_SETTINGS_DIR'=>root},File.join(__dir__,'blit_panel_hosted.py'))
    checks=out[/^BLIT_PANEL_HOSTED_CHECKS (\d+)$/,1]
    retries=out[/^BLIT_PANEL_HOSTED_RETRIES (\d+)$/,1]
    out.scan(/^DRAFT_LOST .*$/).each{|l| warn l}
    abort("panel hosted checks failed #{st}:\n#{out[-60000..]||out}\n--- blit-server ---\n#{File.read(log)[-3000..]||File.read(log)}") unless st.success? && checks
    puts "BLIT_PANEL_PASS hosted=dt_regload+own_process driven=keys+clicks api=actual_blit checks=#{checks} retries=#{retries} " \
         'register=hardware_4+glyphs connect=server_slash+token_masked+0600 rows=sliders_5+backend_source+no_sdl+no_arabic ' \
         'login=staged_not_sent zap=read+off+on hud=on+corner+hibr_section+opacity_step+min restart_after_update=manual+at-login-screen ' \
         'zoom=190to200+160to150+100 compositor=running+older_build+none states=invalid_env+gpu+fallback+frames+input+legacy_font ' \
         'staged=compositor+timing+grid_saved aux=apply_live+save export=no_secrets import=staged conflict=409+draft_kept ' \
         'font=step+drag_held_once+ends_8_64+past_end_nothing+hinting own_font_save=rebased outside_change=said save_failure=503+draft_kept ' \
         'effects=live+steps+tube+mask+empty_panes+burn_in+switches+held_slider+no_staged_save draft=survives_pane_switches_x10+no_settle+under_load restart=confirmed+back ' \
         'refresh=quiet_15s search_hidden_glyphs=no_io auth=401 backoff=15_30_60 invalid_url=said offline=reported other_server=no_token ' \
         'hang=keys_answered+timeout token=restored_new_process+0644_refused+not_in_desktop_json runtime_folders=swept+none_left+link_kept shell_errors=none held_late=none'
  ensure
    File.chmod(0700,root)
    Process.kill('TERM',pid) rescue nil
    Timeout.timeout(10){Process.wait(pid)} rescue nil
  end
end
