class BetterAnonymity < Formula
  desc "macOS CLI for advanced privacy, security hardening, and anonymity"
  homepage "https://github.com/better-wealth/better-anonymity"
  
  url "https://github.com/better-wealth/better-anonymity/archive/refs/tags/v1.1.3.tar.gz"
  sha256 "0b8bbf34c455af09fe97a37583764fb3d04c0cffcb0a822b806f2346c888231a"
  version "1.1.3"
  license "MIT"

  depends_on "curl"
  depends_on "fzf" => :optional

  def install
    # Install the bin directory into the Homebrew Cellar
    bin.install "bin/better-anonymity"
    bin.install_symlink "better-anonymity" => "better-anon"
    bin.install_symlink "better-anonymity" => "b-a"
    
    # Install the lib directory alongside it in the Cellar
    # Because bin/better-anonymity resolves its location via symlinks,
    # the internal relative paths (ROOT_DIR/lib/...) will work perfectly here.
    prefix.install "lib"
    
    # Install configuration and assets
    prefix.install "config" if buildpath.join("config").exist?
    prefix.install "src" if buildpath.join("src").exist?
    prefix.install "tests" if buildpath.join("tests").exist?
    prefix.install "VERSION" if buildpath.join("VERSION").exist?
    zsh_completion.install "completions/_better-anonymity" if buildpath.join("completions/_better-anonymity").exist?
  end

  def caveats
    <<~EOS
      Better Anonymity has been successfully installed!
      
      To start the interactive system configuration menu, run:
        better-anonymity menu

      If you want the global convenience aliases (torify, stay-connected, etc) 
      injected into your shell configuration, run:
        better-anonymity install cli
    EOS
  end

  test do
    # Complete-layout checks: --version must report the formula
    # version (not "Unknown"), and config-backed commands must work
    # (generate-password needs config/eff_short_wordlist.txt). The
    # tap formula once shipped bin/lib only and both were broken.
    assert_match "better-anonymity #{version}", shell_output("#{bin}/better-anonymity --version")
    system "#{bin}/better-anonymity", "generate-password"
    system "#{bin}/better-anonymity", "profiles"
    system "#{bin}/better-anonymity", "transports"
    assert_match "status", shell_output("#{bin}/better-anonymity routing --help")
    assert_match "multitor", shell_output("#{bin}/better-anonymity multitor --help")
  end
end
