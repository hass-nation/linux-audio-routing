Name:           linux-audio-routing
Version:        0.2.0
Release:        1%{?dist}
Summary:        Desktop playback mixer and routing presets for PipeWire
License:        MIT
URL:            https://github.com/hass-nation/linux-audio-routing
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  desktop-file-utils
BuildRequires:  python3-devel
Requires:       python3-pyside6
Requires:       pipewire-utils
Requires:       wireplumber
Requires:       qt6-qtwayland

%description
Control playback stream volume, mute and output routing from a Qt tray mixer.
Save and apply named output assignments for multiple applications.

%prep
%autosetup

%build

%install
install -d %{buildroot}%{_datadir}/%{name}
install -m 0644 graph_watch.py mixer.py mixer_audio.py presets.py routing.py \
    %{buildroot}%{_datadir}/%{name}/
install -Dpm 0755 packaging/linux-audio-routing %{buildroot}%{_bindir}/%{name}
install -Dpm 0644 packaging/io.github.hass_nation.LinuxAudioRouting.desktop \
    %{buildroot}%{_datadir}/applications/io.github.hass_nation.LinuxAudioRouting.desktop

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/io.github.hass_nation.LinuxAudioRouting.desktop

%files
%license LICENSE
%doc README.md
%{_bindir}/%{name}
%{_datadir}/%{name}/
%{_datadir}/applications/io.github.hass_nation.LinuxAudioRouting.desktop
