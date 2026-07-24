# Mool interactive shell (~/.bashrc). Sourced by interactive non-login shells,
# which is what the foot terminals opened inside the desktop are.
[[ $- != *i* ]] && return

# Sensible history + quality-of-life defaults.
HISTCONTROL=ignoreboth
HISTSIZE=5000
HISTFILESIZE=10000
shopt -s histappend checkwinsize

alias ls='ls --color=auto'
alias grep='grep --color=auto'
alias ll='ls -alh'

# indigo user @ cyan host : path -- matches the mool shell accents.
PS1='\[\e[38;5;99m\]\u\[\e[0m\]@\[\e[38;5;44m\]\h\[\e[0m\]:\[\e[38;5;250m\]\w\[\e[0m\]\$ '

# Mool's ambient local-AI shell layer (wtf / unknown-command helper). Login
# shells get this straight from /etc/profile.d; interactive terminals need the
# explicit source here.
[ -r /etc/profile.d/mool-ai.sh ] && . /etc/profile.d/mool-ai.sh
