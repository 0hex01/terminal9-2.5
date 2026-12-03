CXX      ?= g++
PKGS      = gtk+-3.0 vte-2.91 gnutls
CXXFLAGS += -O2 -Wall $(shell pkg-config --cflags $(PKGS))
LDLIBS   += $(shell pkg-config --libs $(PKGS))

PREFIX   ?= /usr/local
BLSH_ARCHIVE = shell/ble-0.4.0-devel3-2.tar.xz
BLSH_PATCH = shell/blesh-terminal9.patch

terminal9: terminal9.cpp history_crypto.hpp history_store.hpp | shell/blesh/ble.sh
	$(CXX) $(CXXFLAGS) -o $@ $< $(LDLIBS)

shell/blesh/ble.sh: $(BLSH_ARCHIVE) $(BLSH_PATCH)
	mkdir -p shell/blesh
	tar -xJf $< --strip-components=1 -C shell/blesh
	patch --batch --forward --fuzz=0 --no-backup-if-mismatch --directory=shell/blesh -p1 < $(BLSH_PATCH)
	touch $@

install: terminal9
	for name in 9private 9clear 9sandbox 9netns 9sandbox-net 9save 9open 9delete; do install -Dm755 network/pane-command "$(DESTDIR)$(PREFIX)/bin/$$name"; done
	install -Dm755 shell/9paste "$(DESTDIR)$(PREFIX)/bin/9paste"
	install -Dm755 shell/9help "$(DESTDIR)$(PREFIX)/bin/9help"
	install -Dm755 shell/9signed-on "$(DESTDIR)$(PREFIX)/bin/9signed-on"
	install -Dm755 shell/9signed-off "$(DESTDIR)$(PREFIX)/bin/9signed-off"
	install -Dm755 shell/9signed-status "$(DESTDIR)$(PREFIX)/bin/9signed-status"
	install -Dm755 terminal9 "$(DESTDIR)$(PREFIX)/bin/terminal9"
	install -Dm644 shell/terminal9.bashrc "$(DESTDIR)$(PREFIX)/share/terminal9/terminal9.bashrc"
	install -Dm644 shell/history.bash "$(DESTDIR)$(PREFIX)/share/terminal9/history.bash"
	install -Dm755 network/history-helper "$(DESTDIR)/usr/libexec/terminal9-network/history-helper"
	cd "$(DESTDIR)/usr/libexec/terminal9-network" && /usr/bin/sha256sum history-helper > manifest.sha256 && chmod 0644 manifest.sha256
	cp -R shell/blesh "$(DESTDIR)$(PREFIX)/share/terminal9/"
	mkdir -p examples/sandbox/share examples/sandbox/opt examples/sandbox/srv examples/sandbox/usr-local
	install -d "$(DESTDIR)$(PREFIX)/share/terminal9/sandboxes"
	rm -rf "$(DESTDIR)$(PREFIX)/share/terminal9/sandboxes/example"
	cp -R examples/sandbox "$(DESTDIR)$(PREFIX)/share/terminal9/sandboxes/example"

package: network/enter
	$(MAKE) install DESTDIR="$(CURDIR)/pkg" PREFIX=/usr
	install -Dm755 network/terminal9-networkctl "$(CURDIR)/pkg/usr/local/bin/terminal9-networkctl"
	install -Dm755 network/pane-command "$(CURDIR)/pkg/usr/libexec/terminal9-network/pane-command"
	install -Dm755 network/9install "$(CURDIR)/pkg/usr/libexec/terminal9-network/9install"
	install -Dm755 network/9apt "$(CURDIR)/pkg/usr/libexec/terminal9-network/9apt"
	install -Dm755 network/terminal9-block "$(CURDIR)/pkg/usr/libexec/terminal9-network/terminal9-block"
	for name in broker launch approve askpass; do install -Dm755 network/$$name.py "$(CURDIR)/pkg/usr/libexec/terminal9-network/$$name"; done
	install -Dm644 network/policy.py "$(CURDIR)/pkg/usr/libexec/terminal9-network/policy.py"
	install -Dm755 network/enter "$(CURDIR)/pkg/usr/libexec/terminal9-network/enter"
	install -d "$(CURDIR)/pkg/etc/systemd/system"
	install -m644 network/terminal9-network.socket network/terminal9-network@.service "$(CURDIR)/pkg/etc/systemd/system/"
	dpkg-deb --root-owner-group --build pkg .

tests/selection: tests/selection.cpp terminal9.cpp history_crypto.hpp history_store.hpp
	$(CXX) $(CXXFLAGS) -o $@ $< $(LDLIBS)

test: tests/selection terminal9
	./tests/selection
	/usr/bin/python3 tests/history.py

clean:
	rm -f terminal9
	rm -f tests/selection
	rm -rf shell/blesh

.DELETE_ON_ERROR:
.PHONY: install package test clean install-network

network/enter: network/enter.c
	$(CC) -O2 -Wall -Wextra -o $@ $<

# Explicit administrator operation only. Grant capabilities to the installed
# root-owned copy, not the build tree. Activation is a separate admin step.
install-network: network/enter
	install -Dm755 -o root -g root network/terminal9-networkctl /usr/local/bin/terminal9-networkctl
	install -d -o root -g root -m755 /usr/libexec/terminal9-network
	install -m755 -o root -g root network/history-helper network/pane-command network/9install network/9apt network/terminal9-block /usr/libexec/terminal9-network/
	for name in broker launch approve askpass; do install -o root -g root -m755 network/$$name.py /usr/libexec/terminal9-network/$$name; done
	install -o root -g root -m644 network/policy.py /usr/libexec/terminal9-network/
	cd /usr/libexec/terminal9-network && /usr/bin/sha256sum history-helper > manifest.sha256 && chmod 0644 manifest.sha256
	install -o root -g root -m755 network/enter /usr/libexec/terminal9-network/enter
	/usr/sbin/setcap cap_sys_admin,cap_setpcap=ep /usr/libexec/terminal9-network/enter
	install -o root -g root -m644 network/terminal9-network.socket network/terminal9-network@.service /etc/systemd/system/
