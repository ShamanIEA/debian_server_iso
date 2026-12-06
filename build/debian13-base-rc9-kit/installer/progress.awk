# BusyBox awk, ANSI VT, ASCII cell widths. Read-only syslog observer.
BEGIN {
    esc=sprintf("%c",27); reset=esc "[0m"; green=esc "[32m"; yellow=esc "[93m"; blue=esc "[36m"; pale=esc "[96m"; white=esc "[37m"; red=esc "[91m"
    split("Hardware|Target disk|Partitioning|Filesystems|Base system|Bootloader|Repository|Packages|Configuration|Validation",names,"|")
    stage=1; done=0; disk="detecting"; table=""; failure=0
    if(rows<24 || cols<76) narrow=1
    left=int((cols-1)*0.30); right=cols-left-3; if(narrow) right=cols-1
    logtop=5; logbottom=rows-3; if(narrow) logtop=19
    capacity=logbottom-logtop+1; if(capacity<1) capacity=1
}
function advance(n) { if(!failure && n==stage+1) { done=n-1; stage=n } }
function keep(s,c,   i,j) {
    if(right<1) return
    if(s=="") s=" "
    for(i=1;i<=length(s);i+=right) { j=++count%capacity; logs[j]=substr(s,i,right); colors[j]=c }
}
function put(y,x,s,c,w) {
    if(y<1 || y>rows || x<1 || x>=cols || w<1) return
    if(w>cols-x) w=cols-x
    s=substr(s,1,w); printf "%s[%d;%dH%s%s%s%s",esc,y,x,c,s,fill(" ",w-length(s)),reset
}
function fill(c,n,  s,i) { s=""; for(i=0;i<n;i++) s=s c; return s }
{
    raw=$0
    if(raw ~ /deb-base: RC9 total installer elapsed: [0-9]+ seconds/) { t=raw; sub(/^.*RC9 total installer elapsed: /,"",t); sub(/ seconds.*$/,"",t); finaltime=t+0; hastime=1 }
    # Only explicit workflow markers advance stages; do not treat arbitrary DEBUG as failure.
    if(raw ~ /Menu item 'disk-detect' selected/) advance(2)
    if(raw ~ /deb-base: Selected disk \/dev\//) {
        advance(3); disk=raw; sub(/^.*Selected disk /,"",disk); sub(/;.*/,"",disk)
    }
    if(raw ~ /kernel: .*Adding [0-9]+k swap on|partman: mke2fs/) advance(4)
    if(raw ~ /Menu item 'bootstrap-base' selected/) advance(5)
    if(raw ~ /Menu item 'grub-installer' selected/) advance(6)
    if(raw ~ /grub-install ran successfully/) grubok=1
    if(raw ~ /\[1\/3\] Copying signed offline repository/ && grubok) advance(7)
    if(raw ~ /\[DEB-BASE\] Install requested packages and dependencies/ && stage>=7) advance(8)
    if(raw ~ /\[DEB-BASE\] Configure accounts, locale and network/ && stage>=8) advance(9)
    if(raw ~ /\[DEB-BASE\] RC9 VALIDATION START/ && stage==9) advance(10)
    if(raw ~ /\[DEB-BASE\] RC9 VALIDATION OK/ && stage==10) validated=1
    if(raw ~ /deb-base: RC9 FINAL VALIDATION OK/ && validated && !failure) { stage=10; done=10 }
    if(raw ~ /deb-base: STOP:|DEB-BASE target configuration failed|DEB-BASE: .* (failed|mismatch)/) { if(!failure) failstage=stage; failure=1 }
    gsub(/[^ -~]/," ",raw); sub(/\^M$/,"",raw)
    color=white
    if(raw ~ /deb-base: STOP:|DEB-BASE target configuration failed|DEB-BASE: .* (failed|mismatch)/) color=red
    else if(tolower(raw) ~ /warning:|warn:|lpm support broken/) color=yellow
    keep(raw,color)
}
END {
    # Draw independently of D-I. Never write into the original journal.
    printf "%s[H%s[2J",esc,esc
    put(1,1,"DEBIAN 13 BASE | v1.0.0-rc.9",pale,cols-1)
    put(2,1,"AUTOMATIC OFFLINE INSTALLATION | " mode " | " disk,white,cols-1)
    put(3,1,fill("-",cols-1),blue,cols-1)
    put(4,1,"INSTALLATION STAGES",pale,narrow?cols-1:left-1)
    for(i=1;i<=10;i++) {
        tag="[...]"; color=blue
        if(i<=done) { tag="[OK] "; color=green }
        else if(i==stage) { tag="[RUN]"; color=yellow }
        if(failure && i==failstage) {tag="[ERR]"; color=red}
        put(i+4,1,sprintf("%02d/10 %s %s",i,tag,(left<26 && !narrow && i==9)?"Config":names[i]),color,narrow?cols-1:left-1)
    }
    barwidth=(narrow?cols-1:left-1)-2; if(barwidth<1) barwidth=1
    filled=int(barwidth*done/10)
    put(15,1,sprintf("Completed: %d/10",done),green,narrow?cols-1:left-1)
    put(16,1,"[" fill("#",filled) fill("-",barwidth-filled) "]",green,narrow?cols-1:left-1)
    if(hastime && done==10) elapsed=finaltime
    if(elapsed<0) elapsed=0
    time=sprintf("%02d:%02d:%02d",int(elapsed/3600),int(elapsed/60)%60,elapsed%60)
    if(!narrow) {
        put(18,1,"Total install time",pale,left-1); put(19,1,time,pale,left-1)
        for(i=4;i<=logbottom;i++) put(i,left,"|",blue,1)
        put(4,left+2,"LIVE LOG",pale,right)
    } else { put(17,1,"Total install time: " time,pale,cols-1); put(18,1,"LIVE LOG",pale,cols-1) }
    n=count<capacity?count:capacity; if(n>logbottom-logtop+1) n=logbottom-logtop+1
    for(i=0;i<n;i++) { j=(count-n+1+i)%capacity; put(logtop+i,narrow?1:left+2,logs[j],colors[j],right) }
    put(rows-2,1,fill("-",cols-1),blue,cols-1)
    put(rows-1,1,"Alt+F1: Progress & Log | Alt+F2: Shell | Alt+F3: Shell",white,cols-1)
    put(rows,1,failure?"Alt+F4: Installer | ERROR - inspect live log":"Alt+F4: Debian Installer",failure?red:white,cols-1)
    printf "%s",reset
}
