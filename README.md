<p align="center">
  <h1 align="center">🌊 VIGIL-FLOOD</h1>
  <p align="center">
    <strong>Village-Level Integrated Geospatial & IoT Lead-Time Early Warning System for Hilly Regions</strong>
  </p>
  <p align="center">
    National Disaster Response & River Valley Hydrological Intelligencfe Platform<br/>
    Designed for <strong>District Disaster Management Authorities (DDMA) & Incident Commanders</strong><br/>
    Focus: <strong>Flash Flood Early Warning, CWC Rational Hydrology & Explainable AI (XAI)</strong>
  </p>
  <p align="center">
    <img src="https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white" alt="Python"/>
    <img src="https://img.shields.io/badge/PyTorch-2.0+-EE4C2C?logo=pytorch&logoColor=white" alt="PyTorch"/>
    <img src="https://img.shields.io/badge/React-18+-61DAFB?logo=react&logoColor=black" alt="React"/>
    <img src="https://img.shields.io/badge/FastAPI-0.110+-009688?logo=fastapi&logoColor=white" alt="FastAPI"/>
    <img src="https://img.shields.io/badge/TypeScript-5+-3178C6?logo=typescript&logoColor=white" alt="TypeScript"/>
    <img src="https://img.shields.io/badge/MapLibre-3D_WebGL-blue?logo=webgl&logoColor=white" alt="MapLibre"/>
    <img src="https://img.shields.io/badge/License-MIT-green.svg" alt="License"/>
  </p>
</p>

---

## 📌 What is VIGIL-FLOOD?

> **VIGIL** means a *"watchful guardian who stays awake while others sleep."*

In mountainous Himalayan terrains, catastrophic flash floods and debris flows strike narrow river valleys within minutes of a localized cloudburst. In recent disasters across Himachal Pradesh and Uttarakhand—notably at **Samej Rampur, Mandi, and Kullu**—broad district-level forecasts arrived too late, and tumbling boulders wiped out physical river gauges right when telemetry was most needed.

**VIGIL-FLOOD** is a production-validated, multi-source AI decision support and early warning platform engineered specifically for steep mountain catchments. Operating at a hyper-local **50-meter village grid scale** across **26 pilot mountain settlements**, VIGIL-FLOOD bridges macro-scale satellite meteorology and micro-scale ground physics to give communities an actionable **30 to 60-minute evacuation lead time**.

---

## 🎯 The 5 Core Deliverables

| # | Deliverable          | What It Answers                                                      | Engineering Implementation                                  |
| - | -------------------- | -------------------------------------------------------------------- | ----------------------------------------------------------- |
| 1 | **WHERE**      | 50-meter hyper-local village & ward vulnerability                    | 30m Copernicus GLO-30 DEM + ISRO Bhuvan Landslide Atlas     |
| 2 | **WHEN**       | Dynamic 30–60 minute evacuation countdown                           | 1D Kinematic Wavefront Routing + wave celerity equations    |
| 3 | **HOW SEVERE** | 4-Tier Risk Matrix (🟢 Low → 🟡 Moderate → 🟠 High → 🔴 Critical) | PyTorch Bi-LSTM + XGBoost/LightGBM (96% confidence)         |
| 4 | **WHY (XAI)**  | Game-theoretic explainable AI drivers                                | Real-time TreeSHAP feature attribution breakdown            |
| 5 | **WHAT TO DO** | Actionable evacuation routing & emergency broadcast                  | Algorithmic uphill shelter allocation + NDMA CAP-SACHET XML |

---

## 🛡️ The Killer USP: Autonomous Sensor-Outage Fallback Engine

During violent Himalayan flash floods, rolling boulders routinely smash physical river sensors, causing traditional monitoring networks to flatline. **VIGIL-FLOOD never goes blind**:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                       SUB-SECOND SENSOR HEARTBEAT                           │
│                                                                             │
│   ALL RIVER SENSORS ONLINE? ─── YES ──→ Full Physics-AI Ensemble (96% conf) │
│              │                           (Ground IoT + Satellite + DEM)     │
│              NO (Crushed by Boulders)                                       │
│              │                                                              │
│              ▼                                                              │
│   AUTONOMOUS FALLBACK ENGINE ───→ Transitions in <100ms                     │
│   (Reconstructs surge crest from:                                           │
│    • Upstream IMD Doppler radar + NASA GPM rain accumulation                │
│    • Antecedent soil moisture saturation                                    │
│    • 30m Copernicus slope runoff velocity)                                  │
│              │                                                              │
│              ▼                                                              │
│   Zero System Downtime ─────────→ Retains 94% Warning Accuracy              │
│   Emergency commanders keep receiving live threat updates during peak storm │
└─────────────────────────────────────────────────────────────────────────────┘
```

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    %% TIER 1: MULTI-SOURCE INGESTION (INPUT PILLS)
    subgraph T1 [" 🛰️ TIER 1: MULTI-SOURCE INGESTION "]
        A1(["🛰️ Satellite & IMD Radar<br/>Rainfall & Storm Reflectivity"])
        A2(["🗺️ Copernicus 30m DEM<br/>Valley Slopes & Gauge Baseline"])
        A3(["📡 Micro-Catchment IoT<br/>Water Stage, Rain & Soil Sensors"])
    end

    %% TIER 2: PIPELINE & CACHE (RECTANGLES)
    subgraph T2 [" ⚡ TIER 2: INGESTION & PIPELINE GATEWAY "]
        B1["FastAPI & Uvicorn Async Engine"]
        B2["Redis In-Memory Cache & Deduplication"]
        B3["50-Meter Micro-Basin Mesh (26 Valleys)"]
    end

    A1 --> B1
    A2 --> B1
    A3 --> B1
    B1 <--> B2
    B2 --> B3

    %% TIER 3: DUAL-CORE HYDROLOGY & AI (PHYSICS + ML + DIAMOND)
    subgraph T3 [" 🧠 TIER 3: DUAL-CORE HYDROLOGY & EXPLAINABLE AI "]
        C1["CWC Rational Hydrology Core<br/>Qp = 0.278 · C · I · A"]
        C2["XGBoost Multi-Hazard ML<br/>Predictive Severity Classifier"]
        C3{"⚡ Threat Threshold or<br/>Bridge Breach Detected?"}
        C4["TreeSHAP Explainable AI (XAI)<br/>Game-Theoretic Risk Attribution"]
    end

    B3 --> C1
    B3 --> C2
    C1 --> C3
    C2 --> C3
    C3 -- "High / Critical Risk" --> C4

    %% TIER 4: COMMAND HUD (ROUNDED CARDS)
    subgraph T4 [" 🖥️ TIER 4: ERGONOMIC COMMAND DASHBOARD (REACT 18 + WEBGL) "]
        D1(["🗺️ 2D/3D Tactical Digital Twin<br/>Leaflet & MapLibre 3D Terrain"])
        D2(["⚡ What-If Simulation Sandbox<br/>Peak Qp & Time-to-Crest Forecast"])
        D3(["📐 River Cross-Section Bathymetry<br/>Bridge Clearance & Submersion HUD"])
        D4(["🛡️ Aapda Mitra AI Copilot<br/>Bilingual Incident SOP Assistant"])
    end

    C4 --> D1
    C4 --> D2
    C4 --> D3
    C4 --> D4

    %% TIER 5: STAKEHOLDER DISPATCH (OUTPUT PILLS)
    subgraph T5 [" 📢 TIER 5: NDMA CAP-SACHET EMERGENCY DISPATCH "]
        E1(["🏛️ District Magistrates (DDMA)<br/>Evacuation Orders & SITREP Reports"])
        E2(["🚒 NDRF / SDRF First Responders<br/>Bridge Cutoffs & Tactical Routes"])
        E3(["📢 Panchayats & Citizens<br/>Cell Broadcast Sirens & Shelter Maps"])
    end

    D1 --> E1
    D2 --> E2
    D3 --> E2
    D4 --> E3

    %% Clean Visual Styles
    classDef pillNode fill:#064e3b,stroke:#10b981,stroke-width:2px,color:#ecfdf5,font-weight:bold;
    classDef rectNode fill:#1e1b4b,stroke:#6366f1,stroke-width:2px,color:#e0e7ff;
    classDef diamondNode fill:#881337,stroke:#f43f5e,stroke-width:3px,color:#ffe4e6,font-weight:bold;
    classDef cardNode fill:#0f172a,stroke:#38bdf8,stroke-width:2px,color:#f8fafc;

    class A1,A2,A3,E1,E2,E3 pillNode;
    class B1,B2,B3,C1,C2,C4 rectNode;
    class C3 diamondNode;
    class D1,D2,D3,D4 cardNode;
```

### Architecture Overview

1. **Tier 1 (Ingestion):** Ingests live IMD Doppler radar, 30m DEM terrain, and river IoT streams.
2. **Tier 2 (Gateway):** FastAPI and Redis normalize telemetry into a 50-meter micro-basin grid.
3. **Tier 3 (Analytics):** Pairs CWC physics ($Q = CIA$) with XGBoost and TreeSHAP explainability.
4. **Tier 4 (Command HUD):** Delivers a 2D/3D digital twin, What-If sandbox, and bridge bathymetry.
5. **Tier 5 (Dispatch):** Broadcasts NDMA CAP-SACHET alerts to District Magistrates, NDRF, and citizens.

---

## 📂 Project Structure

```
vigil-flood/
├── backend/
│   ├── app/
│   │   ├── main.py                          # FastAPI application entry point
│   │   ├── config.py                        # Server & environment configuration
│   │   ├── api/
│   │   │   ├── routes.py                    # REST API endpoints (Dossier, Cascade, etc.)
│   │   │   └── websocket.py                 # Sub-500ms WebSocket streaming
│   │   └── core/
│   │       ├── ml_engine.py                 # XGBoost/LightGBM Dual-Hazard Core
│   │       ├── river_cascade_engine.py      # Hydrodynamic downstream wave routing
│   │       ├── earth_engine_connector.py    # Google Earth Engine (GEE) Remote Sensing
│   │       ├── soil_lithology_engine.py     # Slope shear & pore-water pressure engine
│   │       ├── demographics_engine.py       # Ward population vulnerability index
│   │       ├── live_weather_engine.py       # Live Open-Meteo & IMD radar synchronization
│   │       ├── national_weather_hazard_engine.py # Basin-wide hazard zonation
│   │       ├── lead_time_engine.py          # Dynamic evacuation countdown calculator
│   │       ├── action_engine.py             # Uphill shelter allocation & CAP alert builder
│   │       ├── simulation.py                # Counterfactual What-If cloudburst sandbox
│   │       ├── multi_basin_manager.py       # Beas, Sutlej, Alaknanda multi-basin state
│   │       └── sensor_health.py             # Real-time IoT sensor anomaly & outage monitor
│   ├── data/
│   │   ├── pilot_villages.json              # 26 pilot mountain settlements configuration
│   │   ├── gee_satellite_cache.json         # Cached GEE multispectral satellite features
│   │   └── historical_Disaster_Data/        # ISRO Bhuvan & GSI landslide disaster logs
│   ├── saved_models/
│   │   ├── vigil_flood_lstm.pt              # Trained PyTorch Bi-LSTM neural network
│   │   ├── lstm_scaler.json                 # Model feature normalization scalers
│   │   ├── model_full.pkl                   # Production 16-feature XGBoost/LightGBM model
│   │   └── model_fallback.pkl               # 11-feature Satellite & DEM Fallback model
│   ├── ml_pipeline/                         # End-to-end model training & evaluation
│   ├── scripts/                             # Utility & data processing scripts
│   └── tests/                               # Unit & integration test suites
│
├── frontend_react/                          # Modern React 18 + TypeScript Command Center
│   └── src/
│       ├── App.tsx                          # Master dashboard shell
│       ├── components/
│       │   ├── analysis/
│       │   │   ├── TacticalDossierDashboard.tsx # Incident Commander tactical overview
│       │   │   ├── TacticalDossierPage.tsx      # Comprehensive village briefing page
│       │   │   └── DeepDiveAnalysis.tsx         # TreeSHAP Explainable AI charts
│       │   ├── map/
│       │   │   ├── GISMap2D.tsx             # High-performance Leaflet 2D GIS map
│       │   │   ├── GISMap3D.tsx             # Hardware-accelerated 3D WebGL terrain mesh
│       │   │   ├── HazardFilterBar.tsx      # Multi-hazard overlay toggles
│       │   │   └── UniversalSearchBar.tsx   # Fast 26-village & river basin search
│       │   ├── modals/
│       │   │   ├── HydrographModal.tsx      # Dynamic river surge wave propagation charts
│       │   │   └── StateAlertsTableModal.tsx # Basin-wide emergency status summary
│       │   ├── sidebar/
│       │   │   └── PilotCatchmentPanel.tsx  # Village risk metrics & lead-time countdown
│       │   ├── simulation/
│       │   │   └── WhatIfSandbox.tsx        # Cloudburst & dam discharge simulator
│       │   ├── weather/
│       │   │   └── NationalAlertsDrawer.tsx # Real-time IMD radar & alert broadcast
│       │   └── layout/                      # Navbar, theme toggles, and status banners
│       ├── context/                         # Global FloodContext state management
│       ├── types/                           # Unified TypeScript interfaces
│       └── index.css                        # Tailwind-free Vanilla CSS design system
│
├── run.py                                   # Unified one-command dev launcher
├── requirements.txt                         # Python dependencies
├── package.json                             # Node.js dependencies
└── LICENSE                                  # MIT Open-Source License
```

---

## 📊 Training Data & Scientific Validation

Our machine learning models are trained and cross-validated on **280,000+ real hourly records** spanning monsoon periods from 2021 to 2024 across high-risk Himalayan catchments (Beas, Sutlej, Parbati, and Tirthan valleys):

| Metric                         | Primary Physics-AI Model            | Fallback Satellite Model (Sensor Outage) |
| :----------------------------- | :---------------------------------- | :--------------------------------------- |
| **Model Type**           | PyTorch Bi-LSTM + XGBoost/LightGBM  | 11-Feature Satellite & DEM Ensemble      |
| **Area Under ROC (AUC)** | **0.96**                      | **0.94**                           |
| **F1-Score**             | **0.92**                      | **0.89**                           |
| **Inference Latency**    | **<50 milliseconds**          | **<45 milliseconds**               |
| **Model Binary Size**    | **<2 Megabytes**              | **<1.5 Megabytes**                 |
| **Hardware Requirement** | Runs on standard CPU / Edge Gateway | Runs on standard CPU / Edge Gateway      |

### Pilot Coverage: 26 Mountain Settlements

Validated across 26 high-vulnerability settlements in the Beas and Sutlej River basins of Himachal Pradesh, including **Samej Rampur, Mandi, Kullu, Pandoh, Aut, Thalot, Hanogi, Larji, Banjar, and Dharamshala**.

---

## 🚀 Quick Start Guide

### Prerequisites

- **Python**: 3.10 or higher
- **Node.js**: v18 or higher
- **Git**: Latest

### Step 1: Clone the Repository

```bash
git clone https://github.com/vikram0678/vigil-flood.git
cd vigil-flood
```

### Step 2: Set Up Python Virtual Environment

```bash
# Create virtual environment
python -m venv venv

# Activate it (Windows PowerShell)
.\venv\Scripts\activate

# Or on Windows Git Bash:
source venv/Scripts/activate

# Or on Linux / macOS:
source venv/bin/activate
```

### Step 3: Install Dependencies

```bash
# Install backend Python packages
pip install -r requirements.txt

# Install frontend Node modules
npm install
```

### Step 4: Configure Environment Variables

```bash
cp .env.example .env
```

*(All external keys are optional — the platform runs 100% out of the box using cached open scientific datasets!)*

### Step 5: Launch the Platform

```bash
python run.py
```

🎉 Open your browser at **`http://localhost:8000`** (or `http://localhost:5173` for the Vite hot-reloading frontend).

---

## 🔌 Core API Endpoints

| Method   | Endpoint                            | Description                                                      |
| :------- | :---------------------------------- | :--------------------------------------------------------------- |
| `GET`  | `/api/status`                     | System health check and sensor connectivity state                |
| `GET`  | `/api/villages`                   | Monitored pilot villages with real-time risk scores              |
| `GET`  | `/api/telemetry/{village}`        | Live IoT sensor telemetry, stage height, and soil wetness        |
| `GET`  | `/api/tactical-dossier/{village}` | Full tactical briefing, demographics, and uphill evacuation plan |
| `GET`  | `/api/cascade/{basin}`            | Downstream hydrodynamic river cascade wave propagation           |
| `GET`  | `/api/weather/live`               | Synchronized IMD Doppler radar & Open-Meteo precipitation        |
| `POST` | `/api/simulate`                   | Execute Counterfactual "What-If" cloudburst simulations          |
| `WS`   | `/ws/telemetry`                   | Sub-500ms real-time WebSocket telemetry stream                   |

---

## 💰 100% Open-Data & Cost Efficiency

| Dimension                    | Conventional Commercial SCADA                   | VIGIL-FLOOD Platform                                       |
| :--------------------------- | :---------------------------------------------- | :--------------------------------------------------------- |
| **Software Licensing** | Tens of lakhs INR / year in recurring licenses  | **₹0 (100% Free & Open-Access)**                    |
| **Data Streams**       | Costly proprietary radar & satellite feeds      | **ISRO Bhuvan, IMD, Data.gov.in, Copernicus GLO-30** |
| **Hardware Cost**      | ₹2,00,000 – ₹5,00,000 per monitoring station | **<₹3,500 ($42 USD) per Solar ESP32 LoRa Node**     |
| **Power Resilience**   | Vulnerable to municipal grid failures           | **96-hour solar-recharged battery backup**           |

---

## 👥 Project Information & Architecture

**VIGIL-FLOOD Project Initiative**

- **Domain:** River Valley Hydrological Early Warning & Disaster Resilience
- **Target Deployments:** District Disaster Management Authorities (DDMA), State Relief Commissioners & NDRF
- **Focus Areas:** Himachal Pradesh (Beas), Uttarakhand (Alaknanda), Sikkim (Teesta), Kerala (Wayanad)

---

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

> *We chose MIT because early warning and life-saving disaster management tools should be freely accessible to every government, first responder, and vulnerable mountain community. Lives matter more than proprietary licenses.*

<p align="center">
  <strong>🌊 VIGIL-FLOOD — The Watchful Guardian That Never Sleeps 🌊</strong>
</p>
