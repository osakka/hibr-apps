#!/usr/bin/env ruby
# Blit Glyphs (control-panel/blitglyphs.hibr): the real pane, hosted as
# Hibr hosts it since 0.99.560 (ADR 0050) -- read by a real desktop with the
# Blit pane it needs, run in their one process, and worked through the
# Control Panel window with keys and clicks (tests/blit_glyphs_hosted.py,
# on Hibr's own tests/screen.py) -- against a real blit-server built from
# BLIT_ROOT and against Blit 0.3.133, which has no glyph sets. What the rows
# say is compared with what the gate reads from Blit itself, so the pane is
# never checked against its own reading. The new Blit has a scratch glyph
# store and keys directory (never /var/lib/blit or the release keys), made
# as Blit's own glyph gates make theirs (tools/tests/glyph_store_fixture.rb):
# a set signed with a throwaway key, the same set for one user (uid 1000:
# Blit 0.3.140's user scope, the same id as the system's), the
# administrator's own, and a set signed with a second throwaway key that
# is then removed, Blit started again, so that set is stored and refused --
# one Blit, every state.
#
#   BLIT_ROOT                 the Blit tree (default ../../hw-manager)
#   BLIT_GATE_BINARY          its blit-server (default BLIT_ROOT/build/blit/blit-server)
#   BLIT_GLYPHS_OLD_BINARY    a 0.3.133 blit-server; otherwise built once from
#                             releases/0.3.133.yaml's source_commit (git archive,
#                             tools/build-tcc.sh) and kept in the temporary folder
#   BLIT_GLYPHS_OLD_FONTS     its fonts root (default the archive's, or BLIT_ROOT's)
#   BLIT_GLYPHS_OLD_IME_ROOT  hibr-ime for that build (default
#                             BLIT_ROOT/build/hibr-ime-<its packaging/IME_VERSION>)
#   HIBR_BIN, HIBR_MODPATH,   which Hibr hosts the pane: a tree's build/hibr,
#   HIBR_DESKTOP              build/mods and programs/desktop (default the
#                             installed one); HIBR_TREE, the tree whose
#                             tests/screen.py drives it (default beside
#                             HIBR_DESKTOP)
require 'fileutils'
require 'tmpdir'
require 'open3'
require 'timeout'
require 'socket'
ROOT=File.expand_path('..',__dir__)
BLIT=ENV.fetch('BLIT_ROOT',File.expand_path('../../hw-manager',__dir__))
require File.join(BLIT,'tools/tests/gate_server')
require File.join(BLIT,'tools/tests/glyph_store_fixture')
F=GlyphStoreFixture
BINARY=ENV.fetch('BLIT_GATE_BINARY',File.join(BLIT,'build/blit/blit-server'))
PORT=Integer(ENV.fetch('BLIT_GLYPHS_GATE_PORT','19640'))
OLD_PORT=Integer(ENV.fetch('BLIT_GLYPHS_GATE_OLD_PORT','19641'))
TOKEN='glyphs-test-token'
USER_UID=1000
[PORT,OLD_PORT].each do |p|
  abort("glyphs gate port #{p} occupied") unless begin s=TCPServer.new('127.0.0.1',p);s.close;true;rescue Errno::EADDRINUSE;false;end
end
abort("no blit-server at #{BINARY}") unless File.executable?(BINARY)

# Blit 0.3.133, the release before glyph sets: given, or built from its
# source commit aside from any checkout, once per commit.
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

def old_server
  if (given=ENV['BLIT_GLYPHS_OLD_BINARY'])
    return [given,ENV.fetch('BLIT_GLYPHS_OLD_FONTS',File.join(BLIT,'assets/fonts'))]
  end
  commit=File.read(File.join(BLIT,'releases/0.3.133.yaml'))[/^source_commit:\s*([0-9a-f]{40})\s*$/,1]
  abort('releases/0.3.133.yaml names no source_commit') unless commit
  cache=File.join(Dir.tmpdir,"blit-glyphs-gate-#{Process.uid}-0.3.133-#{commit[0,12]}")
  bin=File.join(cache,'out/blit-server')
  fonts=ENV.fetch('BLIT_GLYPHS_OLD_FONTS',File.join(cache,'src/assets/fonts'))
  return [bin,fonts] if File.executable?(bin) && File.directory?(fonts)
  # Built aside, under a name of this run's, and moved into place whole: a
  # build that fails or is ended (SIGTERM) leaves nothing behind, and only
  # a finished one is kept for the next run.
  FileUtils.rm_rf(cache)
  part="#{cache}.part-#{Process.pid}"
  begin
    src=File.join(part,'src')
    FileUtils.mkdir_p(src)
    ok=system("git -C '#{BLIT}' archive #{commit} | tar -x -C '#{src}'")
    abort("git archive of 0.3.133 (#{commit}) failed") unless ok
    ime=File.read(File.join(src,'packaging/IME_VERSION')).strip
    ime_root=ENV.fetch('BLIT_GLYPHS_OLD_IME_ROOT',File.join(BLIT,"build/hibr-ime-#{ime}"))
    log=File.join(part,'build.log')
    ok=system({'BLIT_IME_ROOT'=>ime_root},'nice','-n','19',File.join(src,'tools/build-tcc.sh'),File.join(part,'out/blit-server'),'server',
              chdir:src,out:log,err:[:child,:out])
    abort("building blit-server 0.3.133 failed:\n#{File.read(log)[-2000..] || File.read(log)}") unless ok
    File.rename(part,cache)
  ensure
    FileUtils.rm_rf(part)
  end
  [bin,fonts]
end

def start_server(binary,port,fonts,dir,extra={})
  FileUtils.mkdir_p(File.join(dir,'input'))
  env={**gate_display_env,**extra,'BLIT_LOGIN_AUTOSTART'=>'0',
       'BLIT_PSF_FONT'=>File.join(fonts,'Blit-Terminus16.psf'),'BLIT_FONT_ROOT'=>fonts,
       'BLIT_SETTINGS_PATH'=>File.join(dir,'settings.json'),'BLIT_INPUT_ROOT'=>File.join(dir,'input'),
       'BLIT_AUTH_TOKEN'=>TOKEN}
  pid=spawn(env,binary,port.to_s,out:File.join(dir,'server.log'),err:[:child,:out])
  Timeout.timeout(10) do
    loop do
      begin
        TCPSocket.new('127.0.0.1',port).close;break
      rescue Errno::ECONNREFUSED
        sleep 0.05
      end
    end
  end
  pid
end

old_bin,old_fonts=old_server
pids=[]
Dir.mktmpdir('blit-glyphs') do |root|
  begin
    # The glyph store: three sets imported, the second key removed, Blit
    # started again on the same store.
    work=File.join(root,'glyphs')
    FileUtils.mkdir_p(work)
    keys=F.keys(work)
    # The administrator's own set carries a licence long enough to page,
    # with a line longer than a row, a tab and a control character.
    long_licence=File.join(work,'long-licence.txt')
    File.write(long_licence,(1..150).map{|i| "Clause #{i}.\tThe licensee may use glyph #{i}; this line is short."}.join("\n")+
               "\n\e[31m"+(1..40).map{|i| "word#{i}"}.join(' ')+"\n"+('y'*230)+" end\n\n")
    FileUtils.cp(File.join(work,'other/other-1.pub'),File.join(keys[:keys],'other-1.pub'))
    store=F.store(work)
    glyph_env={'BLIT_GLYPH_STORE'=>store,'BLIT_GLYPH_KEYS_DIR'=>keys[:keys]}
    sets={
      'x-gatefa'=>F.make_set(File.join(work,'fa'),name:'x-gatefa',release:'6.7.2',glyphs:F.nerd_codes('fa',6),
                             secret:keys[:secret],sign:keys[:sign]),
      'x-gatemine'=>F.make_set(File.join(work,'mine'),name:'x-gatemine',release:'1.0',glyphs:F.nerd_codes('dev',4),
                               licence:long_licence),
      'x-gaterevoked'=>F.make_set(File.join(work,'revoked'),name:'x-gaterevoked',release:'2.1',glyphs:F.nerd_codes('cod',3),
                                  secret:keys[:other_secret],sign:keys[:sign])
    }
    pid=start_server(BINARY,PORT,File.join(BLIT,'assets/fonts'),File.join(root,'new'),glyph_env)
    begin
      sets.each do |id,parts|
        code,body=F.import(PORT,TOKEN,id,parts)
        abort("importing #{id}: #{code} #{body.inspect[0,300]}") unless code==201
      end
      code,body=F.import(PORT,TOKEN,'x-gatefa',sets['x-gatefa'],scope:"users/#{USER_UID}")
      abort("importing x-gatefa for uid #{USER_UID}: #{code} #{body.inspect[0,300]}") unless code==201
    ensure
      Process.kill('TERM',pid) rescue nil
      Timeout.timeout(10){Process.wait(pid)} rescue nil
    end
    File.delete(File.join(keys[:keys],'other-1.pub'))
    pids << start_server(BINARY,PORT,File.join(BLIT,'assets/fonts'),File.join(root,'new'),glyph_env)
    pids << start_server(old_bin,OLD_PORT,old_fonts,File.join(root,'old'))
    out,st=hosted({'BLIT_GATE_URL'=>"http://127.0.0.1:#{PORT}",'BLIT_GATE_TOKEN'=>TOKEN,
                   'BLIT_GATE_OLD_URL'=>"http://127.0.0.1:#{OLD_PORT}",
                   'BLIT_GATE_SIGNED'=>'x-gatefa','BLIT_GATE_OWN'=>'x-gatemine','BLIT_GATE_REFUSED'=>'x-gaterevoked',
                   'BLIT_GATE_LICENCE'=>F::LICENCE,'BLIT_GATE_LONG_LICENCE'=>long_licence,'BLIT_GATE_USER_UID'=>USER_UID.to_s},File.join(__dir__,'blit_glyphs_hosted.py'))
    done=out[/^BLIT_GLYPHS_HOSTED_CHECKS (\d+) version=(\S+) sets=(\d+)$/]
    abort("glyphs hosted checks failed #{st}:\n#{out[-60000..]||out}") unless st.success? && done
    checks,version,sets=$1,$2,$3
    puts "BLIT_GLYPHS_PASS hosted=dt_regload+needs_one_process driven=keys+clicks blit=#{version} checks=#{checks} " \
         "sets=#{sets}_rows_and_counts pages=blit_1+2+back,nerd-dev_1 " \
         "lookup=blit/bluetooth=U+101006,nerd-fa/bluetooth=U+F293,unknown,deprecated,alias,malformed " \
         "installed=signed_loaded+user_#{USER_UID}_same_id+own_unverified+revoked_refused ledger=equal_to_api licence=text_shown_on_ask " \
         "older=0.3.133_needs_0.3.134 none=setup_row+no_io other_server=setup_row auth=401 offline=reported " \
         "hang=keys_answered+timeout draw=page_of_128_under_100ms search_hidden_blit=no_io shell_errors=none held_late=none"
  ensure
    pids.each{|p| Process.kill('TERM',p) rescue nil}
    pids.each{|p| Timeout.timeout(10){Process.wait(p)} rescue nil}
  end
end
