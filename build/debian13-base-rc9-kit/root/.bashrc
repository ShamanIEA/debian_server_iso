# Debian13-Base
[[ $- == *i* ]] || return
export HISTSIZE=50000 HISTFILESIZE=100000 HISTCONTROL=ignoreboth:erasedups
export HISTTIMEFORMAT='%F %T '
shopt -s histappend checkwinsize autocd globstar
PROMPT_COMMAND='history -a; history -n'
PS1='\[\e[92m\]\t-\u@\h:\[\e[0m\]🐹\w\n\$ '
export EDITOR=nano VISUAL=nano
alias apti='apt install' aptu='apt update && apt upgrade -y' apts='apt search' aptr='apt remove'
alias aptc='apt autoremove --purge && apt clean' c='clear' cd..='cd ..' cd~='cd ~' ..='cd ..' ...='cd ../..'
alias dmesg='dmesg --color=always' grep='grep --color=auto' egrep='egrep --color=auto' fgrep='fgrep --color=auto' gcc='gcc -fdiagnostics-color=always'
alias ls='ls --color=auto' ll='ls -lah --color=auto' lt='ls -laht --color=auto' df='df -hT' free='free -h'
alias ports='ss -tulpn' ipb='ip -br -c addr' ipr='ip -c route' jlog='journalctl -xe' jerr='journalctl -p err -b' sc='systemctl' scfailed='systemctl --failed' hist='history' t2='tree -a -L 2' t3='tree -a -L 3'
_mag_ipt() { local bin=$1; shift; "$bin" "$@" --line-numbers -vnL | sed -E $'s/^Chain.*$/\e[4m&\e[0m/; s/^(num.*)$/\e[33m\\1\e[0m/; s/\\b(DROP|REJECT)\\b/\e[31m\\1\e[0m/g; s/\\bACCEPT\\b/\e[32m&\e[0m/g'; }
iptabL() { _mag_ipt iptables "$@"; }
iptabnat() { _mag_ipt iptables -t nat "$@"; }
iptabmangle() { _mag_ipt iptables -t mangle "$@"; }
iptabraw() { _mag_ipt iptables -t raw "$@"; }
ip6tabL() { _mag_ipt ip6tables "$@"; }
ip6tabnat() { _mag_ipt ip6tables -t nat "$@"; }
alias iptabS='iptables -S'
[[ ! -r /usr/share/bash-completion/bash_completion ]] || source /usr/share/bash-completion/bash_completion
