package app

import (
	"bufio"
	"context"
	_ "embed"
	"encoding/base64"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/url"
	"os"
	"os/exec"
	"strings"
	"sync"
)

// installRemote is the script that runs on the NAS (as root) during `ugd install`.
//
//go:embed install_remote.sh
var installRemote string

const (
	defaultImage       = "ghcr.io/neelsatyavolu/ugreen-drive:latest"
	defaultProjectPath = "/volume1/docker/ugreen-drive"
	// askpassEnv marks a run of ugd as ssh's password helper (see AskpassMain).
	askpassEnv       = "UGD_ASKPASS_MODE"
	askpassSecretEnv = "UGD_ASKPASS_SECRET"
)

// sshBinary is the OpenSSH client; tests swap in a fake.
var sshBinary = "ssh"

// AskpassMain handles a run of ugd as SSH_ASKPASS: it prints the NAS password that
// `ugd install` put in its environment and reports true. Called before Run in main.
func AskpassMain(getenv func(string) string, stdout io.Writer) bool {
	if getenv(askpassEnv) != "1" {
		return false
	}
	fmt.Fprintln(stdout, getenv(askpassSecretEnv))
	return true
}

type installOptions struct {
	target      string // [user@]host
	port        string
	path        string
	image       string
	publicURL   string
	ugosURL     string
	name        string
	tz          string
	tunnelToken string
	password    string
	sshOptions  []string
	check       bool
}

type installStep struct {
	Step    string `json:"step"`
	Status  string `json:"status"`
	Message string `json:"message"`
}

type installResult struct {
	OK         bool          `json:"ok"`
	Checked    bool          `json:"check_only,omitempty"`
	LANURL     string        `json:"lan_url,omitempty"`
	PublicURL  string        `json:"public_url,omitempty"`
	Reachable  bool          `json:"public_reachable"`
	Steps      []installStep `json:"steps"`
	NextSteps  []string      `json:"next_steps,omitempty"`
	FailedStep string        `json:"failed_step,omitempty"`
}

const installUsage = "install [USER@]HOST [--public-url URL] [--tunnel-token-cmd CMD] [--password-cmd CMD] [--name NAME] [--ugos-url URL] [--tz ZONE] [--path DIR] [--check]"

func cmdInstall(ctx context.Context, r *runner, args []string) error {
	opts, err := r.parseInstall(args)
	if err != nil {
		return err
	}
	res, err := r.runInstall(ctx, opts)
	if err != nil {
		return err
	}
	if res.OK && !res.Checked {
		res.NextSteps = nextSteps(res)
	}
	emitErr := r.emit(res, func(w io.Writer) {
		for _, s := range res.NextSteps {
			fmt.Fprintln(w, s)
		}
	})
	if !res.OK {
		return exitError{ExitError, "install stopped at " + res.FailedStep}
	}
	return emitErr
}

func (r *runner) parseInstall(args []string) (installOptions, error) {
	fs := flag.NewFlagSet("install", flag.ContinueOnError)
	o := installOptions{}
	var sshOpts multiFlag
	fs.StringVar(&o.port, "port", "", "SSH port (default 22)")
	fs.StringVar(&o.path, "path", defaultProjectPath, "project folder on the NAS")
	fs.StringVar(&o.image, "image", defaultImage, "container image")
	fs.StringVar(&o.publicURL, "public-url", "", "public https address (Cloudflare Tunnel hostname)")
	fs.StringVar(&o.ugosURL, "ugos-url", "", "public https address of the UGOS web interface, for the admin link")
	fs.StringVar(&o.name, "name", "", "drive name shown in the browser")
	fs.StringVar(&o.tz, "tz", "", "time zone, e.g. America/Los_Angeles (default: this computer's)")
	tokenCmd := fs.String("tunnel-token-cmd", "", "command that prints the Cloudflare Tunnel token or install command")
	passCmd := fs.String("password-cmd", "", "command that prints the NAS account's password (for SSH and sudo)")
	fs.Var(&sshOpts, "o", "extra ssh -o option (repeatable)")
	fs.BoolVar(&o.check, "check", false, "only check the NAS; change nothing")
	rest, err := parseFlags(fs, args)
	if err != nil {
		return o, err
	}
	if len(rest) != 1 {
		return o, usagef("usage: ugd %s", installUsage)
	}
	o.target, o.sshOptions = rest[0], sshOpts
	if strings.HasPrefix(o.target, "-") {
		return o, usagef("bad host %q", o.target)
	}
	if o.publicURL != "" {
		u, perr := url.Parse(o.publicURL)
		if perr != nil || u.Scheme != "https" || u.Host == "" || (u.Path != "" && u.Path != "/") {
			return o, usagef("--public-url must look like https://drive.example.com")
		}
		o.publicURL = "https://" + u.Host
	}
	if o.ugosURL != "" {
		u, perr := url.Parse(o.ugosURL)
		if perr != nil || u.Scheme != "https" || u.Host == "" {
			return o, usagef("--ugos-url must look like https://ugos.example.com")
		}
		o.ugosURL = "https://" + u.Host + "/"
	}
	if o.tz == "" {
		o.tz = localZone(r.env.Getenv)
	}
	for _, v := range []string{o.name, o.tz, o.path, o.image} {
		if strings.ContainsAny(v, "'\n\r") {
			return o, usagef("values can't contain quotes or line breaks: %q", v)
		}
	}
	if o.tunnelToken, err = r.secret(*tokenCmd, "UGD_TUNNEL_TOKEN", ""); err != nil {
		return o, err
	}
	o.tunnelToken = tunnelTokenFrom(o.tunnelToken)
	if o.tunnelToken != "" && o.publicURL == "" {
		return o, usagef("a tunnel token needs --public-url (the hostname the tunnel serves)")
	}
	prompt := ""
	if r.env.StdinIsTTY {
		prompt = "Password for " + o.target + " (for SSH and sudo, Enter to use SSH keys): "
	}
	if o.password, err = r.secret(*passCmd, "UGD_NAS_PASSWORD", prompt); err != nil {
		return o, err
	}
	return o, nil
}

// secret reads a value from a command's output, then an environment variable, then
// (on a terminal) a no-echo prompt. Values never go on a command line.
func (r *runner) secret(cmd, envName, prompt string) (string, error) {
	if cmd != "" {
		c := shellCommand(cmd)
		c.Stderr = r.env.Stderr
		out, err := c.Output()
		if err != nil {
			return "", fmt.Errorf("%q failed: %w", cmd, err)
		}
		return strings.TrimSpace(string(out)), nil
	}
	if v := strings.TrimSpace(r.env.Getenv(envName)); v != "" {
		return v, nil
	}
	if prompt != "" && r.env.ReadSecret != nil {
		v, err := r.env.ReadSecret(prompt)
		return strings.TrimSpace(v), err
	}
	return "", nil
}

// tunnelTokenFrom accepts a bare token or Cloudflare's whole "cloudflared … install TOKEN" line.
func tunnelTokenFrom(s string) string {
	fields := strings.Fields(s)
	if len(fields) == 0 {
		return ""
	}
	return fields[len(fields)-1]
}

func localZone(getenv func(string) string) string {
	if tz := getenv("TZ"); tz != "" && !strings.HasPrefix(tz, ":") {
		return tz
	}
	if dest, err := os.Readlink("/etc/localtime"); err == nil {
		if i := strings.Index(dest, "zoneinfo/"); i >= 0 {
			return dest[i+len("zoneinfo/"):]
		}
	}
	return "UTC"
}

// remoteCommand is what ssh runs as the signed-in user. Stdin carries two lines: the
// password (for sudo) and the tunnel token. The password is only piped to sudo -v, so
// with passwordless sudo it is never read as anything else.
func remoteCommand(o installOptions) string {
	mode := "install"
	if o.check {
		mode = "check"
	}
	args := []string{
		"mode=" + mode, "path=" + o.path, "image=" + o.image,
		"public_url=" + o.publicURL, "ugos_url=" + o.ugosURL, "name=" + o.name, "tz=" + o.tz,
	}
	quoted := make([]string, len(args))
	for i, a := range args {
		quoted[i] = shellQuote(a)
	}
	script := base64.StdEncoding.EncodeToString([]byte(installRemote))
	run := `sh -c "$s" ugd-install ` + strings.Join(quoted, " ")
	return `IFS= read -r p; IFS= read -r t; s="$(printf %s '` + script + `' | base64 -d)" || exit 97; ` +
		`if [ "$(id -u)" = 0 ]; then printf '%s\n' "$t" | ` + run + `; exit $?; fi; ` +
		`if ! sudo -n true 2>/dev/null; then ` +
		`[ -n "$p" ] || { echo "UGD sudo fail This account needs a password for sudo: pass --password-cmd."; exit 1; }; ` +
		`printf '%s\n' "$p" | sudo -S -p '' -v 2>/dev/null || { echo "UGD sudo fail sudo refused the password. The account must be a NAS administrator."; exit 1; }; fi; ` +
		`printf '%s\n' "$t" | sudo -n ` + run
}

func shellQuote(s string) string {
	return "'" + strings.ReplaceAll(s, "'", `'\''`) + "'"
}

func (r *runner) sshArgs(o installOptions) []string {
	args := []string{"-o", "ConnectTimeout=15", "-o", "StrictHostKeyChecking=accept-new", "-o", "ServerAliveInterval=15"}
	if o.password != "" {
		args = append(args, "-o", "PreferredAuthentications=password,keyboard-interactive,publickey", "-o", "NumberOfPasswordPrompts=1")
	} else {
		args = append(args, "-o", "BatchMode=yes")
	}
	if o.port != "" {
		args = append(args, "-p", o.port)
	}
	for _, opt := range o.sshOptions {
		args = append(args, "-o", opt)
	}
	return append(args, "--", o.target, remoteCommand(o))
}

func (r *runner) runInstall(ctx context.Context, o installOptions) (installResult, error) {
	res := installResult{Checked: o.check, PublicURL: o.publicURL}
	cmd := exec.CommandContext(ctx, sshBinary, r.sshArgs(o)...)
	cmd.Stdin = strings.NewReader(o.password + "\n" + o.tunnelToken + "\n")
	// ssh's own messages and our progress lines share one writer, one at a time.
	stderr := &lockedWriter{w: r.env.Stderr}
	cmd.Stderr = stderr
	if o.password != "" {
		self, err := os.Executable()
		if err != nil {
			return res, err
		}
		cmd.Env = append(os.Environ(), "SSH_ASKPASS="+self, "SSH_ASKPASS_REQUIRE=force",
			askpassEnv+"=1", askpassSecretEnv+"="+o.password)
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		return res, err
	}
	if err := cmd.Start(); err != nil {
		return res, fmt.Errorf("couldn't run ssh (is OpenSSH installed?): %w", err)
	}
	r.readSteps(out, stderr, &res)
	waitErr := cmd.Wait()
	res.OK = waitErr == nil && res.FailedStep == ""
	if !res.OK && res.FailedStep == "" {
		res.FailedStep = "ssh"
		var exit *exec.ExitError
		if errors.As(waitErr, &exit) && exit.ExitCode() == 255 {
			msg := "Couldn't sign in over SSH. Turn on SSH in UGOS (Control Panel → Terminal) and check the account and password."
			res.Steps = append(res.Steps, installStep{"ssh", "fail", msg})
			fmt.Fprintln(stderr, "✗ "+msg)
		}
	}
	return res, nil
}

// readSteps turns the remote "UGD step status message" lines into progress output.
func (r *runner) readSteps(out io.Reader, progress io.Writer, res *installResult) {
	sc := bufio.NewScanner(out)
	for sc.Scan() {
		f := strings.SplitN(sc.Text(), " ", 4)
		if len(f) != 4 || f[0] != "UGD" {
			continue
		}
		s := installStep{Step: f[1], Status: f[2], Message: f[3]}
		switch {
		case s.Step == "lan_url":
			res.LANURL = s.Message
			continue
		case s.Step == "public_url":
			res.PublicURL = s.Message
			continue
		case s.Step == "public" && s.Status == "ok":
			res.Reachable = true
		case s.Status == "fail":
			res.FailedStep = s.Step
		}
		res.Steps = append(res.Steps, s)
		mark := map[string]string{"ok": "✓", "warn": "!", "fail": "✗", "info": "·"}[s.Status]
		fmt.Fprintf(progress, "%s %s\n", mark, s.Message)
	}
}

func nextSteps(res installResult) []string {
	base := res.LANURL
	if res.Reachable {
		base = res.PublicURL
	}
	steps := []string{
		"Drive: " + base + " (sign in with your NAS account)",
		"Sign this terminal in: ugd login --server " + base,
		"Mac app: curl -fsSL " + base + "/mac/install.sh | sh",
	}
	if res.PublicURL != "" && !res.Reachable {
		steps = append(steps, "Away from home: "+res.PublicURL+" will work once it reaches the drive; run ugd install again to re-check.")
	}
	return steps
}

// lockedWriter serializes writes from several goroutines.
type lockedWriter struct {
	mu sync.Mutex
	w  io.Writer
}

func (l *lockedWriter) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.w.Write(p)
}
