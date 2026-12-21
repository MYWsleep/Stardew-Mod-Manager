using System.Reflection;
[assembly: AssemblyTitle("Stardew Mod Manager Downloader")]
[assembly: AssemblyProduct("Stardew Mod Manager")]
[assembly: AssemblyDescription("Small downloader for Stardew Mod Manager setup; verifies SHA-256 before launch")]
[assembly: AssemblyVersion("2.0.11.0")]
[assembly: AssemblyFileVersion("2.0.11.0")]
namespace StardewModDownloader {
    internal static class BuildInfo {
        public const string Version = "2.0.11";
        public const long Size = 36010001L;
        public const string Sha256 = "b3e6f4949a561ad5da88dedb60d5ca9311dfed95e89ff51d49390927abc484f8";
        public const string VersionUrl = "https://stardew-mod-installer.surge.sh/version.json";
        public static readonly string[] Urls = new string[] {
            "https://github.com/MYWsleep/Stardew-Mod-Manager/releases/download/v2.0.11/StardewModManager-2.0.11-setup.exe",
            "https://stardew-mod-installer.surge.sh/download/StardewModManager-2.0.11-setup.exe"
        };
    }
}
