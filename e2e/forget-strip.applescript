-- Forget one strip, by its art-ac-strip-<id> name, via System Settings > Bluetooth. macOS has no
-- scriptable per-device BLE unpair and the SwiftUI sheet buttons carry no labels, so this navigates by
-- name (the row and both confirmation sheets must name that strip, else it refuses to click — no other
-- device, strip or not, is ever touched) and by structure (the ⓘ button is the one after
-- the name in the row; Forget is the first button in each sheet). The click triggers an async
-- unpair; it doesn't block on the row vanishing. Needs the running terminal's Accessibility +
-- Automation grants (see e2e/README.md). Reads the same list to answer bonded/unbonded (no BLE, no
-- dialog — CoreBluetooth exposes no bond-state query).
--   osascript forget-strip.applescript forget art-ac-strip-<id>
--   osascript forget-strip.applescript check art-ac-strip-<id>   — print "bonded"/"unbonded", forget nothing

property GUARD : "art-ac-strip-"
property PANE_ID : "com.apple.BluetoothSettings"
property PANE_TITLE : "Bluetooth"      -- the window title once the Bluetooth pane is actually showing
property MAX_DEPTH : 16                 -- AX-tree recursion cap
property NAV_TRIES : 30                 -- poll attempts per reveal for the pane to show (× POLL_DELAY)
property FIND_TRIES : 25                -- device-list-poll attempts
property SHEET_TRIES : 30               -- sheet-appearance poll attempts
property POLL_DELAY : 0.15
property SETTLE_DELAY : 0.6             -- let the async unpair start before returning
property ESC_KEY : 53

on run argv
	if (count of argv) is not 2 or (item 1 of argv) is not in {"forget", "check"} then ¬
		error "usage: forget-strip.applescript forget|check " & GUARD & "<id>"
	set checkOnly to (item 1 of argv) is "check"
	set stripName to item 2 of argv
	if stripName does not start with GUARD or (length of stripName) ≤ (length of GUARD) then ¬
		error "refusing: '" & stripName & "' names no single strip"
	if not my openBluetooth() then error "could not open System Settings > Bluetooth"
	set forgotten to 0
	set grp to missing value
	-- Always quit System Settings, even when findRow/forgetOne aborts (a guard refusal) — a window left
	-- open blocks the next connect with a stray pair dialog.
	try
		tell application "System Events" to tell application process "System Settings"
			set grp to my findRow(window 1, stripName)
			if grp is not missing value and not checkOnly then
				my forgetOne(grp, stripName)
				set forgotten to 1
			end if
		end tell
	on error errMsg number errNum
		tell application "System Settings" to quit
		error errMsg number errNum
	end try
	tell application "System Settings" to quit -- we only opened it to read/forget the list
	if checkOnly then
		if grp is not missing value then return "bonded"
		return "unbonded"
	end if
	return "forgot " & forgotten & " " & stripName & " device(s)"
end run

-- Open the Bluetooth pane and confirm it actually showed (the window title becomes "Bluetooth"). A
-- `reveal` issued while System Settings is still launching is dropped and it lands on its default pane
-- (General) — so wait for the window to exist first, then reveal, and re-issue until the title takes.
on openBluetooth()
	tell application "System Settings" to activate
	tell application "System Events"
		repeat NAV_TRIES times
			if (exists window 1 of application process "System Settings") then exit repeat
			delay POLL_DELAY
		end repeat
	end tell
	repeat 3 times
		tell application "System Settings" to reveal pane id PANE_ID
		tell application "System Events" to tell application process "System Settings"
			set frontmost to true
			repeat NAV_TRIES times
				try
					if (title of window 1) is PANE_TITLE then return true
				end try
				delay POLL_DELAY
			end repeat
		end tell
	end repeat
	return false
end openBluetooth

on forgetOne(grp, stripName)
	tell application "System Events" to tell application process "System Settings"
		my clickInfoButtonIn(grp, stripName)

		set info to my waitSheet(window 1, "info sheet")
		if not my namesStrip(info, stripName, 0) then
			key code ESC_KEY
			error "info sheet is not a " & stripName & " device — refusing"
		end if
		set fgtBtn to my firstButton(info, 0) -- Forget is first in document order (left of Done)
		if fgtBtn is missing value then error "no Forget button in info sheet"
		click fgtBtn

		set alert to my waitSheet(info, "forget-confirm alert")
		if not my namesStrip(alert, stripName, 0) then
			key code ESC_KEY
			key code ESC_KEY
			error "confirm alert not about a " & stripName & " device — refusing"
		end if
		set topBtn to my firstButton(alert, 0) -- Forget is first in document order (above Cancel)
		if topBtn is missing value then error "no button in confirm alert"
		click topBtn
		-- The click triggers the unpair; the OS drops the bond and dismisses the sheets
		-- asynchronously (dismissal isn't reliable, the row lingers), so settle briefly and
		-- close — never Escape here, it could Cancel a lingering confirm and undo the forget.
		delay SETTLE_DELAY
	end tell
end forgetOne

on waitSheet(parent, what)
	tell application "System Events"
		repeat SHEET_TRIES times
			try
				if (exists sheet 1 of parent) then return sheet 1 of parent
			end try
			delay POLL_DELAY
		end repeat
	end tell
	error what & " did not appear"
end waitSheet

-- Find the strip's row. Return it the instant the "My Devices" list shows it. Otherwise wait for the
-- pane to finish rendering — signalled by the Nearby-Devices scanning spinner, which sits below the
-- list and appears even with nothing paired — then return missing: strip absent, nothing to forget. No
-- header text, no settle, no full-timeout wait, and it works with zero paired devices.
on findRow(win, stripName)
	tell application "System Events"
		repeat FIND_TRIES times
			set dg to my deviceGroup(win, 0)
			if (dg is not missing value) and (my groupHasStrip(dg, stripName)) then return dg
			if my contentReady(win, 0) then return missing value
			delay POLL_DELAY
		end repeat
	end tell
	return missing value
end findRow

-- The pane has finished rendering once the Nearby-Devices scanning spinner is present (it's below the
-- device list, so everything above it — including My Devices — is drawn), regardless of paired devices.
on contentReady(el, depth)
	if depth > MAX_DEPTH then return false
	tell application "System Events"
		try
			set c to (class of el)
			if c is outline or c is toolbar or c is scroll bar then return false
			if (c as text) is "busy indicator" then return true
		end try
		try
			repeat with k in (UI elements of el)
				if my contentReady(k, depth + 1) then return true
			end repeat
		end try
	end tell
	return false
end contentReady

-- The "My Devices" list group, by structure: a group with both a button (the ⓘ) and a static text row
-- among its children. The toggle group has no button and the search group no static text, so this lands
-- on the device list. Missing until it renders.
on deviceGroup(el, depth)
	if depth > MAX_DEPTH then return missing value
	tell application "System Events"
		try
			set c to (class of el)
			if c is outline or c is toolbar or c is scroll bar then return missing value -- never holds device rows
			if c is group then
				set hasBtn to false
				set hasText to false
				repeat with kid in (UI elements of el)
					set kc to (class of kid)
					if kc is button then set hasBtn to true
					if kc is static text then set hasText to true
				end repeat
				if hasBtn and hasText then return el
			end if
		end try
		try
			repeat with k in (UI elements of el)
				set r to my deviceGroup(k, depth + 1)
				if r is not missing value then return r
			end repeat
		end try
	end tell
	return missing value
end deviceGroup

on groupHasStrip(grp, stripName)
	tell application "System Events"
		repeat with kid in (UI elements of grp)
			try
				if (class of kid is static text) and ((value of kid as text) contains stripName) then return true
			end try
		end repeat
	end tell
	return false
end groupHasStrip

-- Click the ⓘ button on the strip's row by structure, not position (SwiftUI reports
-- missing positions in the content pane): among the row's children in document order,
-- it's the first button AFTER the matching name. `button N of grp` is a clean typed
-- ref (clicking a snapshot-list item mis-resolves).
on clickInfoButtonIn(grp, stripName)
	tell application "System Events"
		set btnOrdinal to 0
		set seenName to false
		set target to 0
		repeat with kid in (UI elements of grp)
			set kc to (class of kid)
			if kc is button then
				set btnOrdinal to btnOrdinal + 1
				if seenName then
					set target to btnOrdinal
					exit repeat
				end if
			else if kc is static text then
				try
					if ((value of kid) as text) contains stripName then set seenName to true
				end try
			end if
		end repeat
		if target is 0 then error "no ⓘ button after " & stripName & " name in row"
		click (button target of grp)
	end tell
end clickInfoButtonIn

-- True iff any static text under the sheet contains the stripName — the backfire guard.
-- Short-circuits on the first match.
on namesStrip(el, stripName, depth)
	if depth > MAX_DEPTH then return false
	tell application "System Events"
		try
			if (class of el) is static text then
				if ((value of el) as text) contains stripName then return true
			end if
		end try
		try
			repeat with k in (UI elements of el)
				if my namesStrip(k, stripName, depth + 1) then return true
			end repeat
		end try
	end tell
	return false
end namesStrip

-- First button in document order under el. In both the info sheet (Forget left of Done)
-- and the confirm alert (Forget above Cancel) the Forget button comes first, so this is
-- Forget without reading any position.
on firstButton(el, depth)
	if depth > MAX_DEPTH then return missing value
	tell application "System Events"
		try
			if (class of el) is button then return el
		end try
		try
			repeat with k in (UI elements of el)
				set r to my firstButton(k, depth + 1)
				if r is not missing value then return r
			end repeat
		end try
	end tell
	return missing value
end firstButton
