import React, { useState } from 'react';
import { useFlood } from '../../context/FloodContext';

export const Navbar: React.FC = () => {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const {
    role,
    setRole,
    setMethodologyOpen,
    setGeomorphicOpen,
    theme,
    toggleTheme,
    startTour,
    basins,
    activeBasinId,
    activeBasin,
    switchBasin,
    activePage,
    openTacticalDossier,
    closeTacticalDossier,
    language,
    setLanguage,
    t
  } = useFlood();

  return (
    <nav className="navbar">
      {/* Zone 1: Identity & Basin Telemetry Context */}
      <div className="navbar-brand-section">
        <a
          href="/"
          className="brand-wrapper brand-anchor-link"
          onClick={(e) => {
            e.preventDefault();
            closeTacticalDossier();
            window.location.hash = '';
          }}
          title="Return to FLASHFLOODS Main Page"
          style={{ textDecoration: 'none', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '10px' }}
        >
          <div className="logo-badge">🌊</div>
          <div className="brand-text-container">
            <div className="brand-title">
              {t('brandTitle')} <span className="brand-tagline">{t('brandTagline')}</span>
            </div>
            <div className="brand-subtitle">
              {activeBasin ? `📍 ${activeBasin.name}` : t('allIndiaValleys')}
            </div>
          </div>
        </a>

        <div className="status-pill live-pill">
          <span className="pulse-dot"></span>
          <span className="status-text">{t('liveStatus')}</span>
        </div>
      </div>

      {/* Zone 2: Intelligence & Decision Support HUD */}
      <div className="navbar-hud-section">
        <div className="hud-pill-group">
          {/* ⚠️ State & National Weather Alerts Table */}
          <button
            id="btn-open-state-alerts"
            className="hud-pill-btn alerts-btn"
            onClick={() => window.dispatchEvent(new CustomEvent('open-state-alerts-table-modal'))}
            title="Open Location & State-wise Weather Alerts Table"
            aria-label="Open State Weather Alerts Table"
          >
            <span>⚡</span> <span className="btn-text">{t('stateAlerts')}</span>
          </button>

          {/* 🛡️ Dedicated Evacuation & Incident Operations Dashboard */}
          <button
            id="btn-open-tactical-dossier"
            className="hud-pill-btn"
            onClick={() => activePage === 'tactical_dossier' ? closeTacticalDossier() : openTacticalDossier()}
            title="Open Dedicated Unified Evacuation Operations Dashboard"
            aria-label="Open Evacuation Operations Dashboard"
            style={{
              background: activePage === 'tactical_dossier' ? 'rgba(56, 189, 248, 0.25)' : undefined,
              borderColor: activePage === 'tactical_dossier' ? '#38bdf8' : undefined,
              color: activePage === 'tactical_dossier' ? '#38bdf8' : undefined,
              fontWeight: 700
            }}
          >
            <span>🛡️</span> <span className="btn-text">{t('evacuationOps')}</span>
          </button>

          <button
            id="btn-open-methodology"
            className="hud-pill-btn"
            onClick={() => setMethodologyOpen(true)}
            title="View Scientific Methodology"
          >
            <span>ℹ️</span> <span className="btn-text">{t('methodology')}</span>
          </button>

          {/* ✨ Interactive Guided Product Tour */}
          <button
            id="btn-start-tour"
            className="hud-pill-btn tour-btn"
            onClick={startTour}
            title="Take a 60-Second Guided Tour"
            aria-label="Start Guided Product Tour"
          >
            <span>✨</span> <span className="btn-text">{t('quickTour')}</span>
          </button>
        </div>
      </div>

      {/* Zone 3: Emergency Actions, Theme & Role Switcher */}
      <div className="navbar-actions-section">

        {/* 🌍 English & Hindi Translator Dropdown */}
        <div className="language-selector-container basin-selector-container" style={{ borderRadius: '12px', marginRight: '16px' }}>
          <select
            id="lang-select"
            className="basin-select-dropdown"
            value={language}
            onChange={(e) => setLanguage(e.target.value as 'en' | 'hi')}
            title="Translate Website"
            aria-label="Translate Website"
            style={{ borderRadius: '8px', cursor: 'pointer', fontWeight: 600 }}
          >
            <option value="en">🇬🇧 English</option>
            <option value="hi">🇮🇳 हिन्दी (Hindi)</option>
          </select>
        </div>

        {/* 📢 CAP-SACHET Emergency Cell Broadcast Center */}
        <button
          id="btn-open-broadcast"
          className="nav-emergency-cta-btn"
          onClick={() => window.dispatchEvent(new CustomEvent('open-emergency-broadcast-modal'))}
          title="Open CAP-SACHET & Cell Broadcast Center"
          aria-label="Open Emergency Broadcast"
        >
          <span className="cta-icon">📢</span> <span className="cta-text">{t('capBroadcast')}</span>
        </button>

        {/* Theme Mode Toggle (Dark / Light) */}
        <button
          id="btn-theme-toggle"
          className="theme-toggle-btn"
          onClick={toggleTheme}
          title={theme === 'dark' ? "Switch to Light Theme" : "Switch to Dark Theme"}
          aria-label="Toggle Theme Mode"
        >
          <span className="theme-toggle-icon">{theme === 'dark' ? '☀️' : '🌙'}</span>
          <span className="theme-toggle-label">{theme === 'dark' ? t('lightTheme') : t('darkTheme')}</span>
        </button>

        <div className="role-switcher">
          <button
            className={`role-btn ${role === 'authority' ? 'active' : ''}`}
            onClick={() => setRole('authority')}
          >
            {t('roleAuthority')}
          </button>
          <button
            className={`role-btn ${role === 'citizen' ? 'active' : ''}`}
            onClick={() => setRole('citizen')}
          >
            {t('roleCitizen')}
          </button>
        </div>

        {/* Mobile Hamburger Menu Toggle Button (Visible <= 1024px) */}
        <button
          className="mobile-hamburger-btn"
          onClick={() => setMobileMenuOpen(!mobileMenuOpen)}
          title="Open Menu"
          aria-label="Open Navigation Menu"
        >
          {mobileMenuOpen ? '✕' : '☰'}
        </button>
      </div>

      {/* Mobile Drawer (Visible when hamburger is toggled on <= 1024px) */}
      {mobileMenuOpen && (
        <div className="navbar-mobile-drawer">
          <div className="mobile-drawer-header">
            <span className="drawer-title">⚡ Navigation & Operations</span>
            <button 
              className="drawer-close-btn"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="Close Menu"
            >
              ✕
            </button>
          </div>
          <div className="mobile-drawer-body">
            {/* Role Switcher */}
            <div className="drawer-section">
              <label className="drawer-label">Portal Mode</label>
              <div className="role-switcher" style={{ width: '100%', display: 'flex' }}>
                <button
                  className={`role-btn ${role === 'authority' ? 'active' : ''}`}
                  onClick={() => { setRole('authority'); setMobileMenuOpen(false); }}
                  style={{ flex: 1 }}
                >
                  {t('roleAuthority')}
                </button>
                <button
                  className={`role-btn ${role === 'citizen' ? 'active' : ''}`}
                  onClick={() => { setRole('citizen'); setMobileMenuOpen(false); }}
                  style={{ flex: 1 }}
                >
                  {t('roleCitizen')}
                </button>
              </div>
            </div>

            {/* Language Selector */}
            <div className="drawer-section" style={{ marginTop: '10px' }}>
              <label className="drawer-label">Language</label>
              <select
                id="mobile-lang-select"
                className="basin-select-dropdown"
                value={language}
                onChange={(e) => {
                  setLanguage(e.target.value as 'en' | 'hi');
                  setMobileMenuOpen(false);
                }}
                style={{ width: '100%', padding: '10px 12px', borderRadius: '8px', fontWeight: 600 }}
              >
                <option value="en">🇬🇧 English</option>
                <option value="hi">🇮🇳 हिन्दी (Hindi)</option>
              </select>
            </div>

            {/* Quick Actions */}
            <div className="drawer-section" style={{ marginTop: '10px' }}>
              <label className="drawer-label">Quick Actions</label>
              <div className="drawer-action-list">
                <button
                  className="drawer-action-btn"
                  onClick={() => {
                    window.dispatchEvent(new CustomEvent('open-state-alerts-table-modal'));
                    setMobileMenuOpen(false);
                  }}
                >
                  <span>⚡</span> {t('stateAlerts')}
                </button>
                <button
                  className="drawer-action-btn"
                  onClick={() => {
                    if (activePage === 'tactical_dossier') closeTacticalDossier();
                    else openTacticalDossier();
                    setMobileMenuOpen(false);
                  }}
                >
                  <span>🛡️</span> {t('evacuationOps')}
                </button>
                <button
                  className="drawer-action-btn"
                  onClick={() => {
                    setMethodologyOpen(true);
                    setMobileMenuOpen(false);
                  }}
                >
                  <span>ℹ️</span> {t('methodology')}
                </button>
                <button
                  className="drawer-action-btn"
                  onClick={() => {
                    startTour();
                    setMobileMenuOpen(false);
                  }}
                >
                  <span>✨</span> {t('quickTour')}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </nav>
  );
};
