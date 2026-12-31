class BetterAnonymity < Formula
  desc "macOS CLI for advanced privacy, security hardening, and anonymity"
  homepage "https://github.com/better-wealth/better-anonymity"
  
  url "https://github.com/better-wealth/better-anonymity/archive/refs/tags/v1.0.5.tar.gz"
  sha256 "79ec7627b60a3d19d9aa0b50a042a3a093b511146a802c2e9b6e31693d68f99b"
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
    # Verify the CLI exists and can print the version/help menu without crashing
    system "#{bin}/better-anonymity", "--version"
  end
end
