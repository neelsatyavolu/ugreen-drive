//go:build !windows

package app

import (
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// fakeSSH stands in for OpenSSH: it saves its arguments and stdin, then prints lines.
func fakeSSH(t *testing.T, output string, exitCode int) (dir string) {
	t.Helper()
	dir = t.TempDir()
	script := "#!/bin/sh\nprintf '%s\\n' \"$@\" > " + dir + "/args\ncat > " + dir + "/stdin\n" +
		"printf '%s\\n' " + shellQuote(output) + "\nenv > " + dir + "/env\nexit " + string(rune('0'+exitCode)) + "\n"
	path := filepath.Join(dir, "ssh")
	if err := os.WriteFile(path, []byte(script), 0o755); err != nil {
		t.Fatal(err)
	}
	old := sshBinary
	sshBinary = path
	t.Cleanup(func() { sshBinary = old })
	return dir
}

func TestInstallSendsSecretsOnStdinNotArgs(t *testing.T) {
	h := newHarness(t)
	dir := fakeSSH(t, "UGD docker ok Docker 29\nUGD health ok up\nUGD lan_url info http://192.168.1.50:8790\nUGD public ok https://drive.example.com reaches this drive.", 0)
	h.env.Getenv = func(k string) string {
		return map[string]string{"UGD_NAS_PASSWORD": "pa ss'word", "UGD_TUNNEL_TOKEN": "cloudflared service install eyJfake"}[k]
	}
	out := h.mustRun(t, "--json", "install", "admin@192.168.1.50", "--public-url", "https://drive.example.com/", "--name", "Family Drive", "--tz", "UTC")

	var res installResult
	if err := json.Unmarshal([]byte(out), &res); err != nil {
		t.Fatalf("bad json %q: %v", out, err)
	}
	if !res.OK || !res.Reachable || res.LANURL != "http://192.168.1.50:8790" || res.PublicURL != "https://drive.example.com" {
		t.Fatalf("unexpected result %+v", res)
	}
	if len(res.NextSteps) == 0 || !strings.Contains(strings.Join(res.NextSteps, "\n"), "ugd login --server https://drive.example.com") {
		t.Fatalf("next steps should point at the public address: %v", res.NextSteps)
	}
	args, _ := os.ReadFile(filepath.Join(dir, "args"))
	stdin, _ := os.ReadFile(filepath.Join(dir, "stdin"))
	env, _ := os.ReadFile(filepath.Join(dir, "env"))
	if strings.Contains(string(args), "pa ss'word") || strings.Contains(string(args), "eyJfake") {
		t.Fatal("a secret leaked into the ssh command line")
	}
	if string(stdin) != "pa ss'word\neyJfake\n" {
		t.Fatalf("stdin should be password then the bare token, got %q", stdin)
	}
	if !strings.Contains(string(env), "SSH_ASKPASS_REQUIRE=force") || !strings.Contains(string(env), askpassEnv+"=1") {
		t.Fatal("ssh should get ugd as its askpass helper when there is a password")
	}
	if !strings.Contains(string(args), "'name=Family Drive'") || !strings.Contains(string(args), "StrictHostKeyChecking=accept-new") {
		t.Fatalf("unexpected ssh args:\n%s", args)
	}
}

func TestInstallReportsTheFailedStep(t *testing.T) {
	h := newHarness(t)
	fakeSSH(t, "UGD docker fail Docker isn't installed.", 1)
	h.env.Getenv = func(string) string { return "" }
	if code := h.run("install", "admin@192.168.1.50"); code != ExitError {
		t.Fatalf("exit %d, want %d", code, ExitError)
	}
	if !strings.Contains(h.stderr.String(), "✗ Docker isn't installed.") {
		t.Fatalf("stderr: %q stdout: %q", h.stderr.String(), h.stdout.String())
	}
}

func TestInstallWithoutPasswordUsesBatchMode(t *testing.T) {
	h := newHarness(t)
	dir := fakeSSH(t, "UGD check ok Ready", 0)
	h.env.Getenv = func(string) string { return "" }
	h.mustRun(t, "install", "--check", "admin@192.168.1.50")
	args, _ := os.ReadFile(filepath.Join(dir, "args"))
	if !strings.Contains(string(args), "BatchMode=yes") || !strings.Contains(string(args), "'mode=check'") {
		t.Fatalf("args:\n%s", args)
	}
}

func TestInstallRejectsBadInput(t *testing.T) {
	h := newHarness(t)
	h.env.Getenv = func(k string) string {
		if k == "UGD_TUNNEL_TOKEN" {
			return "eyJfake"
		}
		return ""
	}
	for _, args := range [][]string{
		{"install"},
		{"install", "-oProxyCommand=x"},
		{"install", "nas", "--public-url", "http://drive.example.com"},
		{"install", "nas", "--name", "it's"},
		{"install", "nas", "--ugos-url", "http://ugos.example.com"},
		{"install", "nas"}, // a token without --public-url
	} {
		if code := h.run(args...); code != ExitUsage {
			t.Errorf("%v: exit %d, want %d", args, code, ExitUsage)
		}
	}
}

func TestAskpassMainPrintsTheSecret(t *testing.T) {
	var out strings.Builder
	env := map[string]string{askpassEnv: "1", askpassSecretEnv: "s3cret"}
	if !AskpassMain(func(k string) string { return env[k] }, &out) || out.String() != "s3cret\n" {
		t.Fatalf("got %q", out.String())
	}
	if AskpassMain(func(string) string { return "" }, &out) {
		t.Fatal("should only act as askpass when marked")
	}
}

// The NAS side: run the real script against a fake root with fake docker/curl/ss.
func TestRemoteScriptWritesComposeAndEnv(t *testing.T) {
	root := t.TempDir()
	bin := t.TempDir()
	for _, d := range []string{"ugreen", "volume1", "volume2"} {
		os.MkdirAll(filepath.Join(root, d), 0o755)
	}
	fake := map[string]string{
		"docker": "#!/bin/sh\necho \"$@\" >> " + bin + "/docker.log\ncase \"$1\" in inspect) exit 1;; --version) echo 'Docker version 29.0.0, build x';; esac\nexit 0\n",
		"curl":   "#!/bin/sh\necho '{\"status\":\"ok\",\"drive\":\"abc123\"}'\n",
		"ss":     "#!/bin/sh\nexit 0\n",
		"ip":     "#!/bin/sh\necho '1.1.1.1 via 192.168.1.1 dev eth0 src 192.168.1.50 uid 0'\n",
	}
	for name, body := range fake {
		os.WriteFile(filepath.Join(bin, name), []byte(body), 0o755)
	}
	cmd := exec.Command("sh", "-c", installRemote, "ugd-install", "mode=install",
		"path=/volume1/docker/ugreen-drive", "image=example/drive:1", "public_url=https://drive.example.com",
		"ugos_url=https://ugos.example.com/", "name=Family Drive", "tz=UTC")
	cmd.Env = append(os.Environ(), "UGD_ROOT="+root, "PATH="+bin+":"+os.Getenv("PATH"))
	cmd.Stdin = strings.NewReader("eyJfake\n")
	out, err := cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	for _, want := range []string{"UGD start ok", "UGD lan_url info http://192.168.1.50:8790", "UGD public ok"} {
		if !strings.Contains(string(out), want) {
			t.Errorf("missing %q in:\n%s", want, out)
		}
	}
	compose, _ := os.ReadFile(filepath.Join(root, "volume1/docker/ugreen-drive/compose.yaml"))
	for _, want := range []string{"image: example/drive:1", "- /volume1:/data/volume1", "- /volume2:/data/volume2", "env_file: .env"} {
		if !strings.Contains(string(compose), want) {
			t.Errorf("compose missing %q:\n%s", want, compose)
		}
	}
	envPath := filepath.Join(root, "volume1/docker/ugreen-drive/.env")
	env, _ := os.ReadFile(envPath)
	for _, want := range []string{"DRIVE_NAME='Family Drive'", "TUNNEL_TOKEN='eyJfake'", "PUBLIC_BASE_URL='https://drive.example.com'", "SETUP_DONE='1'", "UGOS_ADMIN_PATH='https://ugos.example.com/'"} {
		if !strings.Contains(string(env), want) {
			t.Errorf(".env missing %q:\n%s", want, env)
		}
	}
	if info, _ := os.Stat(envPath); info.Mode().Perm() != 0o600 {
		t.Errorf(".env mode %v, want 0600", info.Mode().Perm())
	}

	// A second run without a token keeps the saved one and replaces the name.
	cmd = exec.Command("sh", "-c", installRemote, "ugd-install", "mode=install",
		"path=/volume1/docker/ugreen-drive", "image=example/drive:1", "name=New Name")
	cmd.Env = append(os.Environ(), "UGD_ROOT="+root, "PATH="+bin+":"+os.Getenv("PATH"))
	cmd.Stdin = strings.NewReader("\n")
	out, err = cmd.CombinedOutput()
	if err != nil {
		t.Fatalf("%v\n%s", err, out)
	}
	if !strings.Contains(string(out), "UGD public_url info https://drive.example.com") {
		t.Errorf("a rerun should report the saved public address:\n%s", out)
	}
	env, _ = os.ReadFile(envPath)
	if !strings.Contains(string(env), "TUNNEL_TOKEN='eyJfake'") || !strings.Contains(string(env), "DRIVE_NAME='New Name'") ||
		strings.Contains(string(env), "Family Drive") {
		t.Errorf("rerun .env:\n%s", env)
	}
}

func TestRemoteScriptRefusesPathsOffAVolume(t *testing.T) {
	cmd := exec.Command("sh", "-c", installRemote, "ugd-install", "mode=check", "path=/tmp/drive")
	cmd.Env = append(os.Environ(), "UGD_ROOT="+t.TempDir(), "PATH="+fakeDockerOK(t)+":"+os.Getenv("PATH"))
	cmd.Stdin = strings.NewReader("\n")
	out, _ := cmd.CombinedOutput()
	if !strings.Contains(string(out), "UGD path fail") {
		t.Fatalf("got:\n%s", out)
	}
}

func fakeDockerOK(t *testing.T) string {
	bin := t.TempDir()
	os.WriteFile(filepath.Join(bin, "docker"), []byte("#!/bin/sh\n[ \"$1\" = --version ] && echo 'Docker version 29'\nexit 0\n"), 0o755)
	return bin
}

// QUIC (the tunnel) wants 7.5 MB UDP buffers; UGOS caps them at 4 MB. The
// script raises a lower cap, persists it for reboots, and never lowers one.
func TestRemoteScriptRaisesTunnelBuffers(t *testing.T) {
	run := func(rmem, wmem string) (root, out string) {
		root = t.TempDir()
		for _, d := range []string{"ugreen", "volume1", "proc/sys/net/core"} {
			os.MkdirAll(filepath.Join(root, d), 0o755)
		}
		os.WriteFile(filepath.Join(root, "proc/sys/net/core/rmem_max"), []byte(rmem+"\n"), 0o644)
		os.WriteFile(filepath.Join(root, "proc/sys/net/core/wmem_max"), []byte(wmem+"\n"), 0o644)
		bin := t.TempDir()
		for name, body := range map[string]string{
			"docker": "#!/bin/sh\ncase \"$1\" in inspect) exit 1;; --version) echo 'Docker version 29.0.0, build x';; esac\nexit 0\n",
			"curl":   "#!/bin/sh\necho '{\"status\":\"ok\",\"drive\":\"abc123\"}'\n",
			"ss":     "#!/bin/sh\nexit 0\n",
			"ip":     "#!/bin/sh\necho '1.1.1.1 via 192.168.1.1 dev eth0 src 192.168.1.50 uid 0'\n",
		} {
			os.WriteFile(filepath.Join(bin, name), []byte(body), 0o755)
		}
		cmd := exec.Command("sh", "-c", installRemote, "ugd-install", "mode=install",
			"path=/volume1/docker/ugreen-drive", "image=example/drive:1")
		cmd.Env = append(os.Environ(), "UGD_ROOT="+root, "PATH="+bin+":"+os.Getenv("PATH"))
		cmd.Stdin = strings.NewReader("\n")
		b, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatalf("%v\n%s", err, b)
		}
		return root, string(b)
	}
	read := func(root, rel string) string {
		b, _ := os.ReadFile(filepath.Join(root, rel))
		return strings.TrimSpace(string(b))
	}

	root, out := run("4194304", "16777216")
	if got := read(root, "proc/sys/net/core/rmem_max"); got != "7500000" {
		t.Errorf("rmem_max = %s, want 7500000", got)
	}
	if got := read(root, "proc/sys/net/core/wmem_max"); got != "16777216" {
		t.Errorf("wmem_max = %s, a higher cap must be left alone", got)
	}
	conf := read(root, "etc/sysctl.d/90-ugreen-drive-tunnel.conf")
	if !strings.Contains(conf, "net.core.rmem_max = 7500000") || !strings.Contains(out, "UGD buffers ok") {
		t.Errorf("persisted conf %q, output:\n%s", conf, out)
	}
	if !strings.Contains(conf, "net.core.wmem_max = 16777216") {
		t.Errorf("the saved conf must not lower a higher cap on reboot: %q", conf)
	}

	// Already raised to ours (by hand or an earlier run) but never saved: save it.
	root, out = run("7500000", "7500000")
	if conf := read(root, "etc/sysctl.d/90-ugreen-drive-tunnel.conf"); !strings.Contains(conf, "net.core.rmem_max = 7500000") || !strings.Contains(out, "kept after reboot") {
		t.Errorf("an unsaved raised cap must be persisted: %q\n%s", conf, out)
	}

	root, out = run("8388608", "8388608")
	if _, err := os.Stat(filepath.Join(root, "etc/sysctl.d/90-ugreen-drive-tunnel.conf")); err == nil || strings.Contains(out, "UGD buffers") {
		t.Errorf("caps already high: nothing should be written or reported:\n%s", out)
	}
}
