use serde::{Deserialize, Serialize};
use std::collections::{HashMap, HashSet};

pub const APP_NAME: &str = "WinExhale";
pub const APP_VERSION: &str = "2.0.0";

pub const HIGH_PERF_GUID: &str = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c";
pub const BALANCED_GUID: &str = "381b4222-f694-41f0-9685-ff5bb260df2e";

#[derive(Debug, Clone, Serialize)]
pub struct LocalizedText {
    pub en: &'static str,
    pub fr: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct BloatApp {
    pub en: &'static str,
    pub fr: &'static str,
    pub pattern: &'static str,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct RegTuple {
    pub key: &'static str,
    pub value: &'static str,
    pub reg_type: &'static str,
    pub data: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct PrivacyItem {
    pub key: &'static str,
    pub title: LocalizedText,
    pub desc: LocalizedText,
    pub service: Option<&'static str>,
    pub regs: &'static [RegTuple],
}

#[derive(Debug, Clone, Serialize)]
pub struct AnnoyanceItem {
    pub key: &'static str,
    pub title: LocalizedText,
    pub desc: LocalizedText,
    pub tweak_regs: &'static [RegTuple],
    pub default_regs: &'static [RegTuple],
}

#[derive(Debug, Clone, Serialize)]
pub struct DnsServer {
    pub key: &'static str,
    pub name: &'static str,
    pub primary: &'static str,
    pub secondary: &'static str,
    pub desc: LocalizedText,
}

#[derive(Debug, Clone, Serialize)]
pub struct AppEntry {
    pub name: &'static str,
    pub id: &'static str,
    pub desc: &'static str,
}

#[derive(Debug, Clone, Serialize)]
pub struct AppCategory {
    pub category: &'static str,
    pub apps: &'static [AppEntry],
}

pub const BLOAT_APPS: &[BloatApp] = &[
    BloatApp { en: "Cortana", fr: "Cortana", pattern: "Microsoft.549981C3F5F10" },
    BloatApp { en: "Bing News", fr: "Actualités Bing", pattern: "Microsoft.BingNews" },
    BloatApp { en: "Bing Weather", fr: "Météo Bing", pattern: "Microsoft.BingWeather" },
    BloatApp { en: "Feedback Hub", fr: "Hub de commentaires", pattern: "Microsoft.WindowsFeedbackHub" },
    BloatApp { en: "Get Help", fr: "Obtenir de l'aide", pattern: "Microsoft.GetHelp" },
    BloatApp { en: "Tips (Get Started)", fr: "Astuces (Prise en main)", pattern: "Microsoft.Getstarted" },
    BloatApp { en: "Office Hub (Get Office)", fr: "Hub Office", pattern: "Microsoft.MicrosoftOfficeHub" },
    BloatApp { en: "Xbox Console Companion", fr: "Compagnon Xbox", pattern: "Microsoft.XboxApp" },
    BloatApp { en: "Xbox Game Bar (Win+G)", fr: "Barre de jeu Xbox (Win+G)", pattern: "Microsoft.XboxGamingOverlay" },
    BloatApp { en: "Xbox Speech-to-Text Overlay", fr: "Superposition vocale Xbox", pattern: "Microsoft.XboxSpeechToTextOverlay" },
    BloatApp { en: "Solitaire Collection", fr: "Solitaire Microsoft", pattern: "Microsoft.MicrosoftSolitaireCollection" },
    BloatApp { en: "3D Viewer", fr: "Visionneuse 3D", pattern: "Microsoft.Microsoft3DViewer" },
    BloatApp { en: "Print 3D", fr: "Print 3D", pattern: "Microsoft.Print3D" },
    BloatApp { en: "Candy Crush Saga", fr: "Candy Crush Saga", pattern: "king.com.CandyCrushSaga" },
    BloatApp { en: "Candy Crush Soda Saga", fr: "Candy Crush Soda Saga", pattern: "king.com.CandyCrushSodaSaga" },
    BloatApp { en: "Bubble Witch 3 Saga", fr: "Bubble Witch 3 Saga", pattern: "king.com.BubbleWitch3Saga" },
    BloatApp { en: "Skype", fr: "Skype", pattern: "Microsoft.SkypeApp" },
    BloatApp { en: "Spotify", fr: "Spotify", pattern: "SpotifyAB.SpotifyMusic" },
    BloatApp { en: "Microsoft Teams (personal)", fr: "Microsoft Teams (personnel)", pattern: "MSTeams" },
    BloatApp { en: "Clipchamp", fr: "Clipchamp", pattern: "Clipchamp.Clipchamp" },
    BloatApp { en: "Your Phone", fr: "Votre téléphone (Your Phone)", pattern: "Microsoft.YourPhone" },
];

pub const PRIVACY_ITEMS: &[PrivacyItem] = &[
    PrivacyItem {
        key: "diagtrack",
        title: LocalizedText {
            en: "Disable the Diagnostics Tracking service (DiagTrack)",
            fr: "Désactiver le service de suivi de diagnostic (DiagTrack)",
        },
        desc: LocalizedText {
            en: "Stops the Connected User Experiences and Telemetry service.",
            fr: "Arrête le service « Expériences des utilisateurs connectés et télémétrie ».",
        },
        service: Some("DiagTrack"),
        regs: &[],
    },
    PrivacyItem {
        key: "dmwappush",
        title: LocalizedText {
            en: "Disable the WAP Push service (dmwappushservice)",
            fr: "Désactiver le service WAP Push (dmwappushservice)",
        },
        desc: LocalizedText {
            en: "Legacy device-management channel, unused on most PCs.",
            fr: "Canal de gestion hérité, inutilisé sur la plupart des PC.",
        },
        service: Some("dmwappushservice"),
        regs: &[],
    },
    PrivacyItem {
        key: "adid",
        title: LocalizedText {
            en: "Disable the Advertising ID",
            fr: "Désactiver l'identifiant publicitaire",
        },
        desc: LocalizedText {
            en: "Prevents apps from using a unique ID for personalized ads.",
            fr: "Empêche les apps d'utiliser un identifiant unique pour les publicités personnalisées.",
        },
        service: None,
        regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo",
                value: "Enabled",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKLM\SOFTWARE\Policies\Microsoft\Windows\AdvertisingInfo",
                value: "DisabledByPolicy",
                reg_type: "REG_DWORD",
                data: "1",
            },
        ],
    },
    PrivacyItem {
        key: "wer",
        title: LocalizedText {
            en: "Disable Windows Error Reporting",
            fr: "Désactiver le rapport d'erreurs Windows",
        },
        desc: LocalizedText {
            en: "Stops crash reports from being sent to Microsoft.",
            fr: "Empêche l'envoi des rapports de plantage à Microsoft.",
        },
        service: None,
        regs: &[
            RegTuple {
                key: r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting",
                value: "Disabled",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting",
                value: "DontShowUI",
                reg_type: "REG_DWORD",
                data: "1",
            },
        ],
    },
    PrivacyItem {
        key: "cortana",
        title: LocalizedText {
            en: "Disable Cortana and cloud search",
            fr: "Désactiver Cortana et la recherche cloud",
        },
        desc: LocalizedText {
            en: "Disables Cortana policies and background cloud synchronization.",
            fr: "Désactive les stratégies Cortana et la synchronisation cloud en arrière-plan.",
        },
        service: None,
        regs: &[
            RegTuple {
                key: r"HKLM\SOFTWARE\Policies\Microsoft\Windows\Windows Search",
                value: "AllowCortana",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKLM\SOFTWARE\Policies\Microsoft\Windows\Windows Search",
                value: "AllowCloudSearch",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\SOFTWARE\Microsoft\Personalization\Settings",
                value: "AcceptedPrivacyPolicy",
                reg_type: "REG_DWORD",
                data: "0",
            },
        ],
    },
    PrivacyItem {
        key: "telemetry",
        title: LocalizedText {
            en: "Set diagnostic data to the minimum level",
            fr: "Données de diagnostic au niveau minimal",
        },
        desc: LocalizedText {
            en: "Sets AllowTelemetry to Basic (required data only).",
            fr: "Définit AllowTelemetry sur Basique (données requises uniquement).",
        },
        service: None,
        regs: &[
            RegTuple {
                key: r"HKLM\SOFTWARE\Policies\Microsoft\Windows\DataCollection",
                value: "AllowTelemetry",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\DataCollection",
                value: "AllowTelemetry",
                reg_type: "REG_DWORD",
                data: "1",
            },
        ],
    },
];

pub const ANNOYANCE_ITEMS: &[AnnoyanceItem] = &[
    AnnoyanceItem {
        key: "sticky_keys",
        title: LocalizedText {
            en: "Disable Sticky Keys prompt (Shift 5 times)",
            fr: "Désactiver le raccourci des touches rémanentes (Maj 5x)",
        },
        desc: LocalizedText {
            en: "Prevents popup prompts when pressing Shift 5 times in games.",
            fr: "Empêche l'apparition de la boîte de dialogue lors de frappes répétées sur Maj.",
        },
        tweak_regs: &[RegTuple {
            key: r"HKCU\Control Panel\Accessibility\StickyKeys",
            value: "Flags",
            reg_type: "REG_SZ",
            data: "506",
        }],
        default_regs: &[RegTuple {
            key: r"HKCU\Control Panel\Accessibility\StickyKeys",
            value: "Flags",
            reg_type: "REG_SZ",
            data: "510",
        }],
    },
    AnnoyanceItem {
        key: "bing_search",
        title: LocalizedText {
            en: "Disable Bing web search in Start Menu",
            fr: "Désactiver la recherche web Bing dans le menu Démarrer",
        },
        desc: LocalizedText {
            en: "Restricts search to local files and apps without querying Bing servers.",
            fr: "Limite la recherche aux fichiers locaux sans interroger les serveurs Bing.",
        },
        tweak_regs: &[
            RegTuple {
                key: r"HKCU\Software\Policies\Microsoft\Windows\Explorer",
                value: "DisableSearchBoxSuggestions",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search",
                value: "BingSearchEnabled",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search",
                value: "CortanaConsent",
                reg_type: "REG_DWORD",
                data: "0",
            },
        ],
        default_regs: &[
            RegTuple {
                key: r"HKCU\Software\Policies\Microsoft\Windows\Explorer",
                value: "DisableSearchBoxSuggestions",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search",
                value: "BingSearchEnabled",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Search",
                value: "CortanaConsent",
                reg_type: "REG_DWORD",
                data: "1",
            },
        ],
    },
    AnnoyanceItem {
        key: "lock_screen_ads",
        title: LocalizedText {
            en: "Disable Lock Screen ads, tips & suggestions",
            fr: "Désactiver les pubs et astuces sur l'écran de verrouillage",
        },
        desc: LocalizedText {
            en: "Removes promotional content, trivia, and marketing suggestions on the lock screen.",
            fr: "Supprime les suggestions promotionnelles et astuces sur l'écran de verrouillage.",
        },
        tweak_regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
                value: "SubscribedContent-338387Enabled",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
                value: "RotatingLockScreenOverlayEnabled",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
                value: "SubscribedContent-310093Enabled",
                reg_type: "REG_DWORD",
                data: "0",
            },
        ],
        default_regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
                value: "SubscribedContent-338387Enabled",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
                value: "RotatingLockScreenOverlayEnabled",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\ContentDeliveryManager",
                value: "SubscribedContent-310093Enabled",
                reg_type: "REG_DWORD",
                data: "1",
            },
        ],
    },
    AnnoyanceItem {
        key: "taskbar_widgets",
        title: LocalizedText {
            en: "Disable Taskbar Widgets / News & Interests",
            fr: "Désactiver les widgets et actualités de la barre des tâches",
        },
        desc: LocalizedText {
            en: "Hides the widgets feed button and news ticker from the Windows taskbar.",
            fr: "Masque le bouton des widgets et les actualités de la barre des tâches.",
        },
        tweak_regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                value: "TaskbarDa",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Feeds",
                value: "ShellFeedsTaskbarViewMode",
                reg_type: "REG_DWORD",
                data: "2",
            },
        ],
        default_regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                value: "TaskbarDa",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Feeds",
                value: "ShellFeedsTaskbarViewMode",
                reg_type: "REG_DWORD",
                data: "0",
            },
        ],
    },
    AnnoyanceItem {
        key: "show_hidden_ext",
        title: LocalizedText {
            en: "Show hidden files & file extensions by default",
            fr: "Afficher les fichiers cachés et extensions de fichiers",
        },
        desc: LocalizedText {
            en: "Always display file extensions (.exe, .txt) and hidden system folders in Explorer.",
            fr: "Affiche toujours les extensions de fichiers et éléments masqués dans l'Explorateur.",
        },
        tweak_regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                value: "HideFileExt",
                reg_type: "REG_DWORD",
                data: "0",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                value: "Hidden",
                reg_type: "REG_DWORD",
                data: "1",
            },
        ],
        default_regs: &[
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                value: "HideFileExt",
                reg_type: "REG_DWORD",
                data: "1",
            },
            RegTuple {
                key: r"HKCU\Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced",
                value: "Hidden",
                reg_type: "REG_DWORD",
                data: "2",
            },
        ],
    },
];

pub const DNS_SERVERS: &[DnsServer] = &[
    DnsServer {
        key: "cloudflare",
        name: "Cloudflare",
        primary: "1.1.1.1",
        secondary: "1.0.0.1",
        desc: LocalizedText {
            en: "Fastest public resolver & privacy focused (1.1.1.1 / 1.0.0.1)",
            fr: "Résolveur ultra-rapide et respectueux de la vie privée (1.1.1.1 / 1.0.0.1)",
        },
    },
    DnsServer {
        key: "google",
        name: "Google Public DNS",
        primary: "8.8.8.8",
        secondary: "8.8.4.4",
        desc: LocalizedText {
            en: "Reliable global infrastructure & speed (8.8.8.8 / 8.8.4.4)",
            fr: "Infrastructure mondiale ultra-fiable et rapide (8.8.8.8 / 8.8.4.4)",
        },
    },
    DnsServer {
        key: "quad9",
        name: "Quad9 (Security)",
        primary: "9.9.9.9",
        secondary: "149.112.112.112",
        desc: LocalizedText {
            en: "Blocks malicious domains, phishing & malware (9.9.9.9 / 149.112.112.112)",
            fr: "Bloque les domaines malveillants, phishing et malwares (9.9.9.9 / 149.112.112.112)",
        },
    },
    DnsServer {
        key: "adguard",
        name: "AdGuard (Ad-blocking)",
        primary: "94.140.14.14",
        secondary: "94.140.15.15",
        desc: LocalizedText {
            en: "Blocks ads, trackers, and malicious domains (94.140.14.14 / 94.140.15.15)",
            fr: "Bloque publicités, traceurs et domaines malveillants (94.140.14.14 / 94.140.15.15)",
        },
    },
];

pub const APP_PACKAGES: &[AppCategory] = &[
    AppCategory {
        category: "cat_browsers",
        apps: &[
            AppEntry { name: "Brave Browser", id: "Brave.Brave", desc: "Fast & private browser with adblock" },
            AppEntry { name: "Mozilla Firefox", id: "Mozilla.Firefox", desc: "Fast, customizable open-source browser" },
            AppEntry { name: "Google Chrome", id: "Google.Chrome", desc: "Google's popular web browser" },
        ],
    },
    AppCategory {
        category: "cat_utilities",
        apps: &[
            AppEntry { name: "7-Zip", id: "7zip.7zip", desc: "High-compression file archiver" },
            AppEntry { name: "Notepad++", id: "Notepad++.Notepad++", desc: "Lightweight code & text editor" },
            AppEntry { name: "Microsoft PowerToys", id: "Microsoft.PowerToys", desc: "System utilities for power users" },
        ],
    },
    AppCategory {
        category: "cat_media",
        apps: &[
            AppEntry { name: "VLC Media Player", id: "VideoLAN.VLC", desc: "Universal multimedia player" },
            AppEntry { name: "OBS Studio", id: "OBSProject.OBSStudio", desc: "Live streaming & video recording" },
            AppEntry { name: "Spotify", id: "Spotify.Spotify", desc: "Digital music streaming service" },
        ],
    },
    AppCategory {
        category: "cat_gaming",
        apps: &[
            AppEntry { name: "Steam", id: "Valve.Steam", desc: "Digital gaming distribution platform" },
            AppEntry { name: "Discord", id: "Discord.Discord", desc: "Voice, video, and text communication" },
            AppEntry { name: "Epic Games Launcher", id: "EpicGames.EpicGamesLauncher", desc: "Gaming store & Unreal hub" },
        ],
    },
    AppCategory {
        category: "cat_dev",
        apps: &[
            AppEntry { name: "Visual Studio Code", id: "Microsoft.VisualStudioCode", desc: "Code editing redefined" },
            AppEntry { name: "Git", id: "Git.Git", desc: "Distributed version control system" },
            AppEntry { name: "Python 3.12", id: "Python.Python.3.12", desc: "Python programming language runtime" },
        ],
    },
];

pub const KNOWN_SERVICES: &[&str] = &["DiagTrack", "dmwappushservice", "SysMain", "WSearch"];
pub const ALLOWED_SERVICE_STARTUPS: &[&str] = &["Automatic", "Manual", "Disabled", "AutomaticDelayedStart"];
pub const ALLOWED_SERVICE_STATUSES: &[&str] = &["Running", "Stopped"];

/// Canonical registry entry spec in the application allowlist.
#[derive(Debug, Clone)]
pub struct RegistrySpec {
    pub canonical_key: &'static str,
    pub canonical_val: &'static str,
    pub allowed_types: HashSet<&'static str>,
}

/// Typed registry value compatible with Python v1.3.1 backup.json format.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(untagged)]
pub enum RegDataValue {
    Dword(u64),
    Text(String),
}

/// Exact backup.json schema for a single registry value.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct RegBackupEntry {
    pub exists: bool,
    #[serde(rename = "type", skip_serializing_if = "Option::is_none")]
    pub reg_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<serde_json::Value>,
}

/// Exact backup.json schema for a single service.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ServiceBackupEntry {
    pub exists: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub startup_type: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub status: Option<String>,
}

pub fn is_policy_reg_key(full_key: &str) -> bool {
    let wrapped = format!("\\{}\\", full_key.to_ascii_lowercase());
    wrapped.contains("\\policies\\")
}

pub fn parse_typed_reg_json(reg_type: &str, raw_data: &str) -> serde_json::Value {
    if reg_type == "REG_DWORD" {
        let n: u64 = raw_data.parse().unwrap_or(0);
        serde_json::Value::from(n)
    } else {
        serde_json::Value::from(raw_data)
    }
}

pub fn known_registry_specs() -> HashMap<(String, String), RegistrySpec> {
    let mut map: HashMap<(String, String), RegistrySpec> = HashMap::new();
    let mut add = |t: &RegTuple| {
        let norm = (t.key.to_ascii_lowercase(), t.value.to_ascii_lowercase());
        map.entry(norm)
            .and_modify(|s| {
                s.allowed_types.insert(t.reg_type);
            })
            .or_insert_with(|| {
                let mut set = HashSet::new();
                set.insert(t.reg_type);
                RegistrySpec {
                    canonical_key: t.key,
                    canonical_val: t.value,
                    allowed_types: set,
                }
            });
    };
    for item in PRIVACY_ITEMS {
        for t in item.regs {
            add(t);
        }
    }
    for item in ANNOYANCE_ITEMS {
        for t in item.tweak_regs {
            add(t);
        }
        for t in item.default_regs {
            add(t);
        }
    }
    map
}

pub fn applied_registry_targets() -> HashMap<(String, String), (&'static str, serde_json::Value)> {
    let mut map = HashMap::new();
    for item in PRIVACY_ITEMS {
        for t in item.regs {
            map.insert(
                (t.key.to_ascii_lowercase(), t.value.to_ascii_lowercase()),
                (t.reg_type, parse_typed_reg_json(t.reg_type, t.data)),
            );
        }
    }
    for item in ANNOYANCE_ITEMS {
        for t in item.tweak_regs {
            map.insert(
                (t.key.to_ascii_lowercase(), t.value.to_ascii_lowercase()),
                (t.reg_type, parse_typed_reg_json(t.reg_type, t.data)),
            );
        }
    }
    map
}

pub fn canonical_service_name(name: &str) -> Option<&'static str> {
    let low = name.to_ascii_lowercase();
    KNOWN_SERVICES
        .iter()
        .copied()
        .find(|svc| svc.to_ascii_lowercase() == low)
}

/// Explicit Windows 10/11 default registry states (used ONLY after user confirmation when no backup exists).
/// AcceptedPrivacyPolicy is intentionally omitted (never modified without a user backup).
pub fn windows_default_registry() -> HashMap<(String, String), RegBackupEntry> {
    let mut defaults: HashMap<(String, String), RegBackupEntry> = HashMap::new();

    // 1. Privacy non-policy explicit defaults (AcceptedPrivacyPolicy omitted!)
    let privacy_non_policy = [
        (r"HKCU\Software\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 1u64),
        (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "Disabled", 0u64),
        (r"HKLM\SOFTWARE\Microsoft\Windows\Windows Error Reporting", "DontShowUI", 0u64),
    ];
    for (k, v, val) in privacy_non_policy {
        defaults.insert(
            (k.to_ascii_lowercase(), v.to_ascii_lowercase()),
            RegBackupEntry {
                exists: true,
                reg_type: Some("REG_DWORD".to_string()),
                data: Some(serde_json::Value::from(val)),
            },
        );
    }

    // 2. Annoyances default_regs (with Policies keys mapped to delete)
    for item in ANNOYANCE_ITEMS {
        for t in item.default_regs {
            let norm = (t.key.to_ascii_lowercase(), t.value.to_ascii_lowercase());
            if is_policy_reg_key(t.key) {
                defaults.insert(
                    norm,
                    RegBackupEntry { exists: false, reg_type: None, data: None },
                );
            } else {
                defaults.insert(
                    norm,
                    RegBackupEntry {
                        exists: true,
                        reg_type: Some(t.reg_type.to_string()),
                        data: Some(parse_typed_reg_json(t.reg_type, t.data)),
                    },
                );
            }
        }
    }

    // 3. All remaining Policies keys in PRIVACY_ITEMS / ANNOYANCE_ITEMS -> delete value
    for (norm, spec) in known_registry_specs() {
        if !defaults.contains_key(&norm) && is_policy_reg_key(spec.canonical_key) {
            defaults.insert(
                norm,
                RegBackupEntry { exists: false, reg_type: None, data: None },
            );
        }
    }

    defaults
}

/// Explicit Windows 10/11 default service states.
pub fn windows_default_services() -> HashMap<&'static str, ServiceBackupEntry> {
    let mut m = HashMap::new();
    m.insert(
        "DiagTrack",
        ServiceBackupEntry {
            exists: true,
            startup_type: Some("Automatic".to_string()),
            status: Some("Running".to_string()),
        },
    );
    m.insert(
        "dmwappushservice",
        ServiceBackupEntry {
            exists: true,
            startup_type: Some("Manual".to_string()),
            status: Some("Stopped".to_string()),
        },
    );
    m.insert(
        "SysMain",
        ServiceBackupEntry {
            exists: true,
            startup_type: Some("Automatic".to_string()),
            status: Some("Running".to_string()),
        },
    );
    m.insert(
        "WSearch",
        ServiceBackupEntry {
            exists: true,
            startup_type: Some("AutomaticDelayedStart".to_string()),
            status: Some("Running".to_string()),
        },
    );
    m
}
