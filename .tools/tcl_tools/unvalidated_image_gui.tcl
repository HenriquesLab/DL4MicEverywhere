
#! /usr/local/bin/wish

# Asked only for an explicitly selected older version that did not pass
# validation (pip check and/or framework or notebook imports; the reasons are
# the second argument). Prints 1 when the user chooses to launch it anyway
# as NOT VALIDATED, and 0 otherwise (Cancel is the default, also on close).

# Opens the dialog in front of the terminal window (see window_utils.tcl).
source [file join [file dirname [file normalize [info script]]] window_utils.tcl]

set docker_tag [lindex $argv 0]
set reasons [lindex $argv 1]
if {$reasons eq ""} {
    set reasons "validation checks failed"
}

set width 720
set height 250
set width_offset [expr {([winfo vrootwidth .] - $width) / 2}]
set height_offset [expr {([winfo vrootheight .] - $height) / 2}]

proc finish {code} {
    puts $code
    exit 0
}

wm protocol . WM_DELETE_WINDOW {finish 0}
wm title . "Older image not validated"
wm geometry . ${width}x${height}+${width_offset}+${height_offset}
wm minsize . 620 210

frame .fr -padx 16 -pady 14
pack .fr -fill both -expand 1

grid columnconfigure .fr 0 -weight 1

label .fr.title -font {TkDefaultFont 10 bold} \
    -text "This older image did not pass validation."
grid .fr.title -row 0 -column 0 -sticky w

label .fr.tag -text "Image: $docker_tag\nProblem: $reasons" -anchor w -wraplength 680 -justify left
grid .fr.tag -row 1 -column 0 -sticky ew -pady {10 0}

label .fr.question \
    -text "It may still work, but DL4MicEverywhere cannot vouch for it. The terminal shows the reported problems. If you launch it, the session is recorded as NOT VALIDATED in docker_info.txt in your results folder." \
    -anchor w -wraplength 680 -justify left
grid .fr.question -row 2 -column 0 -sticky ew -pady {12 14}

frame .fr.buttons
grid .fr.buttons -row 3 -column 0 -sticky ew
grid columnconfigure .fr.buttons 0 -weight 1
grid columnconfigure .fr.buttons 1 -weight 1

ttk::button .fr.buttons.cancel -text "Cancel" -command {finish 0} -default active
ttk::button .fr.buttons.accept -text "Launch anyway (not validated)" -command {finish 1}

grid .fr.buttons.cancel -row 0 -column 0 -padx 8
grid .fr.buttons.accept -row 0 -column 1 -padx 8

bind . <Return> {finish 0}
bind . <Escape> {finish 0}
focus .fr.buttons.cancel

dl4me_bring_to_front
