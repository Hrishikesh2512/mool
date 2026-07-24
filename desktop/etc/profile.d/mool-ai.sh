# mool-ai.sh -- Mool's ambient local-AI shell layer.
#
# Makes the local assistant part of the shell itself, not just a command you
# remember to run:
#
#   wtf                 explain why your LAST command failed (and how to fix it)
#   wtf <command...>    explain a specific command
#   <unknown command>   get a one-line AI suggestion for what you probably meant
#
# Everything runs through `mool ai` -> a local Ollama model, so nothing leaves
# the machine. Ollama is delivered hybrid (installed on first use), so this hook
# never triggers a heavy install on its own: the unknown-command helper stays
# silent until the model is already set up, and points you at `mool ai`
# otherwise.
#
# Sourced by login shells via /etc/profile.d, and by interactive foot terminals
# via ~/.bashrc. Bash-only and interactive-only.

[ -n "$BASH_VERSION" ] || return 0
case $- in *i*) ;; *) return 0 ;; esac

# The model the hook would use (kept in sync with mool-ailib's default) so the
# unknown-command helper can check "is that model already pulled?" cheaply.
__mool_ai_model="${MOOL_AI_MODEL:-${OLLAMA_MODEL:-llama3.2}}"

# Snapshot the last command's text and exit status at every prompt, so `wtf`
# with no argument knows what just failed.
__mool_ai_snapshot() {
    __mool_ai_status=$?
    __mool_ai_lastcmd=$(HISTTIMEFORMAT='' history 1 2>/dev/null | sed 's/^[ ]*[0-9][0-9]*[ *]*//')
    return $__mool_ai_status
}
case ";${PROMPT_COMMAND:-};" in
    *";__mool_ai_snapshot;"*) ;;
    *) PROMPT_COMMAND="__mool_ai_snapshot${PROMPT_COMMAND:+;$PROMPT_COMMAND}" ;;
esac

# wtf [command...] -- ask the local AI why the last (or a given) command failed.
# Explains from the command text + exit status (it does NOT re-run the command,
# which would be unsafe). For an explanation of a command's real output, run it
# through `mool ai error -- <command>` instead.
wtf() {
    local cmd status
    if [ "$#" -gt 0 ]; then
        cmd="$*"; status='?'
    else
        cmd="${__mool_ai_lastcmd:-}"; status="${__mool_ai_status:-?}"
    fi
    [ -n "$cmd" ] || { echo "wtf: no previous command to explain" >&2; return 1; }
    command -v mool-ai >/dev/null 2>&1 || { echo "wtf: mool ai is unavailable" >&2; return 1; }
    printf 'Command: %s\nExit status: %s\n' "$cmd" "$status" | mool-ai error
}

# Unknown command -> a one-line AI suggestion. Only engages when the model is
# already pulled, so a typo never kicks off a download; otherwise it just points
# at `mool ai`. Returns 127 to preserve normal "command not found" semantics.
command_not_found_handle() {
    printf 'bash: %s: command not found\n' "$1" >&2
    if command -v mool-ai >/dev/null 2>&1 && command -v ollama >/dev/null 2>&1 \
       && ollama list 2>/dev/null | awk '{print $1}' | grep -q "^${__mool_ai_model}\(:\| \|$\)"; then
        printf '\033[2mmool ai: \033[0m' >&2
        mool-ai "The shell command \"$*\" was not found on Arch Linux. In ONE short line, give the single most likely intended command, or the package that provides it." >&2 2>/dev/null
    else
        printf '\033[2mtip: `mool ai "%s"` for AI help (sets up local AI on first use)\033[0m\n' "$1" >&2
    fi
    return 127
}
