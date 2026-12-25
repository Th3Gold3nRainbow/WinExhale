use std::collections::HashSet;

use winexhale_core::catalog::{
    applied_registry_targets, is_policy_reg_key, known_registry_specs, windows_default_registry,
    windows_default_services, ANNOYANCE_ITEMS, APP_NAME, APP_PACKAGES, APP_VERSION, BLOAT_APPS,
    DNS_SERVERS, KNOWN_SERVICES, PRIVACY_ITEMS,
};
use winexhale_core::sys_paths::fmt_bytes;

#[test]
fn test_catalog_completeness_and_unique_keys() {
    assert_eq!(APP_NAME, "WinExhale");
    assert_eq!(APP_VERSION, "2.0.0");
    assert_eq!(BLOAT_APPS.len(), 21);
    assert_eq!(PRIVACY_ITEMS.len(), 6);
    assert_eq!(ANNOYANCE_ITEMS.len(), 5);
    assert_eq!(DNS_SERVERS.len(), 4);
    assert_eq!(APP_PACKAGES.len(), 5);
    let total_apps: usize = APP_PACKAGES.iter().map(|c| c.apps.len()).sum();
    assert_eq!(total_apps, 15);

    let priv_keys: HashSet<_> = PRIVACY_ITEMS.iter().map(|i| i.key).collect();
    assert_eq!(priv_keys.len(), PRIVACY_ITEMS.len());

    let annoy_keys: HashSet<_> = ANNOYANCE_ITEMS.iter().map(|i| i.key).collect();
    assert_eq!(annoy_keys.len(), ANNOYANCE_ITEMS.len());

    let dns_keys: HashSet<_> = DNS_SERVERS.iter().map(|i| i.key).collect();
    assert_eq!(dns_keys.len(), DNS_SERVERS.len());
}

#[test]
fn test_known_registry_specs_and_defaults_invariants() {
    let specs = known_registry_specs();
    let applied = applied_registry_targets();
    let defaults = windows_default_registry();

    assert!(!specs.is_empty());
    assert_eq!(specs.len(), applied.len());

    // Every policy key in specs must default to deletion (exists: false)
    for (norm, spec) in &specs {
        if is_policy_reg_key(spec.canonical_key) {
            let def = defaults.get(norm).expect("policy key must be in defaults");
            assert!(!def.exists, "Policy key {} must default to delete", spec.canonical_key);
        }
    }

    // Every known service must have a verified Windows default
    let svc_defs = windows_default_services();
    for svc in KNOWN_SERVICES {
        assert!(svc_defs.contains_key(svc), "Missing Windows default for {svc}");
    }
}

#[test]
fn test_fmt_bytes_formatting() {
    assert_eq!(fmt_bytes(0), "0 B");
    assert_eq!(fmt_bytes(512), "512 B");
    assert_eq!(fmt_bytes(1024), "1.0 KB");
    assert_eq!(fmt_bytes(1024 * 1024 * 5), "5.0 MB");
}

#[test]
fn test_frontend_i18n_parity_theme_and_tauri_version_consistency() {
    let manifest_dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let root = manifest_dir.parent().unwrap().parent().unwrap();

    // 1. i18n EN/FR key parity & zero duplicates
    let i18n_src = std::fs::read_to_string(root.join("dist").join("i18n.js")).unwrap();
    let en_start = i18n_src.find("en: {").expect("en block");
    let fr_start = i18n_src.find("fr: {").expect("fr block");
    let en_block = &i18n_src[en_start..fr_start];
    let fr_block = &i18n_src[fr_start..];
    let key_re = regex::Regex::new(r"(?m)^\s{4}([a-zA-Z0-9_]+):").unwrap();
    let mut en_keys = HashSet::new();
    for cap in key_re.captures_iter(en_block) {
        let k = cap[1].to_string();
        assert!(en_keys.insert(k.clone()), "Duplicate EN i18n key: {k}");
    }
    let mut fr_keys = HashSet::new();
    for cap in key_re.captures_iter(fr_block) {
        let k = cap[1].to_string();
        assert!(fr_keys.insert(k.clone()), "Duplicate FR i18n key: {k}");
    }
    assert_eq!(en_keys, fr_keys, "EN and FR i18n keys must match 1:1");
    assert!(en_keys.len() >= 90);

    // 2. OLED Crimson Blue palette & requested fonts present in dist/styles.css
    let css = std::fs::read_to_string(root.join("dist").join("styles.css")).unwrap();
    for token in ["#000000", "#0C0D12", "#F43F5E", "#7C3AED", "#2563EB", "Plus Jakarta Sans", "Inter"] {
        assert!(css.contains(token), "Missing design token {token} in styles.css");
    }

    // 3. Version consistency across workspace Cargo.toml, catalog.rs, and tauri.conf.json
    let tauri_conf = std::fs::read_to_string(root.join("src-tauri").join("tauri.conf.json")).unwrap();
    assert!(tauri_conf.contains(&format!("\"version\": \"{APP_VERSION}\"")));

    // 4. Regression guard: open_widget MUST be async fn to prevent WebView2 STA deadlock on Windows
    let tauri_lib = std::fs::read_to_string(root.join("src-tauri").join("src").join("lib.rs")).unwrap();
    assert!(
        tauri_lib.contains("async fn open_widget"),
        "open_widget must be async fn to avoid WebView2 CreateCoreWebView2Controller deadlock on Windows"
    );
}
