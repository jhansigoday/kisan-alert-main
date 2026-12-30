// Base Backend API configuration dynamically loaded
const BACKEND_URL = window.location.protocol === "file:"
  ? "http://127.0.0.1:5000"
  : "";

// Global State
let currentLang = "en";
let isDarkMode = false;
let registeredFarmer = null;
let farmerSessionToken = localStorage.getItem("krushakseva_farmer_token") || "";
let publicContactsConfig = {};
let chatHistory = [];
let detectedLocationName = null;
let analyticsLocationDetected = false;

function normalizePhone(phone) {
  const digits = String(phone || "").replace(/\D/g, "");
  return digits.slice(-10);
}

function getFarmerAuthHeaders() {
  const headers = { "Content-Type": "application/json" };
  if (farmerSessionToken) {
    headers["X-Farmer-Token"] = farmerSessionToken;
  }
  return headers;
}

async function loadPublicConfig() {
  try {
    const res = await fetch(`${BACKEND_URL}/api/public-config`);
    if (!res.ok) return;
    publicContactsConfig = (await res.json()) || {};

    const helplineStatus = document.getElementById("phone-call-status");
    if (helplineStatus && publicContactsConfig.helpline_phone) {
      helplineStatus.textContent = `Helpline Active: ${publicContactsConfig.helpline_phone}`;
    }

    const linkMap = [
      ["sos-link-meo", "MEO", publicContactsConfig.meo_phone || publicContactsConfig.officer_phone],
      ["sos-link-lab", "Lab", publicContactsConfig.lab_phone],
      ["sos-link-pest", "Pest Unit", publicContactsConfig.pest_unit_phone],
      ["sos-link-relief", "State Relief", publicContactsConfig.state_relief_phone || "1070"]
    ];
    linkMap.forEach(([elemId, label, phone]) => {
      const el = document.getElementById(elemId);
      if (!el) return;
      const span = el.querySelector("span");
      if (phone) {
        el.href = `tel:${phone}`;
        if (span) span.textContent = `${label}: ${phone}`;
      } else {
        el.href = "#";
        if (span) span.textContent = `${label}: Set in .env`;
      }
    });
  } catch (err) {
    console.warn("Could not load public contact config:", err);
  }
}

function saveLocalProfile(profile) {
  const normalizedPhone = normalizePhone(profile && profile.phone);
  if (!normalizedPhone) return;

  if (profile && profile.farmer_token) {
    farmerSessionToken = profile.farmer_token;
    localStorage.setItem("krushakseva_farmer_token", farmerSessionToken);
  }

  const storedProfile = { ...profile, phone: normalizedPhone };
  if (storedProfile.soil_ph === undefined && storedProfile.soil_pH !== undefined) {
    storedProfile.soil_ph = storedProfile.soil_pH;
  }
  delete storedProfile.soil_pH;
  delete storedProfile.farmer_token;

  const allProfiles = JSON.parse(localStorage.getItem("krushakseva_all_profiles") || "{}");
  allProfiles[normalizedPhone] = storedProfile;
  localStorage.setItem("krushakseva_all_profiles", JSON.stringify(allProfiles));
  localStorage.setItem("krushakseva_phone", normalizedPhone);
  localStorage.setItem("krushakseva_profile", JSON.stringify(storedProfile));
  registeredFarmer = storedProfile;
}
let detectedLat = null;
let detectedLon = null;

function toggleSignOutButton() {
  const signOutBtn = document.getElementById("signOutBtn");
  if (signOutBtn) {
    signOutBtn.style.display = registeredFarmer ? "block" : "none";
  }
}

function translateMandiTerm(term) {
  if (!term) return "";
  if (currentLang !== "te") return term;
  const mappings = {
    "Rice (Paddy)": "వరి (ప్యాడీ)",
    "Rice": "వరి",
    "Paddy": "వరి",
    "Groundnut": "వేరుశనగ",
    "Maize (Corn)": "మొక్కజొన్న (కార్న్)",
    "Maize": "మొక్కజొన్న",
    "Corn": "మొక్కజొన్న",
    "Cotton": "పత్తి",
    "Wheat": "గోధుమలు",
    "Tomato": "టొమాటో",
    "Potato": "బంగాళాదుంప",
    "Chilli": "మిరప",
    "Chickpea": "శనగలు",
    "Mustard": "ఆవాలు",
    "Grape": "ద్రాక్ష",
    "Apple": "ఆపిల్",
    "Pepper_bell": "మిరప / బెల్ పెప్పర్",
    "Nellore Mandi": "నెల్లూరు మండి",
    "Kavali Mandi": "కావలి మండి",
    "Guntur Mandi": "గుంటూరు మండి",
    "Visakhapatnam Mandi": "విశాఖపట్నం మండి",
    "Anakapalle Mandi": "అనకాపల్లి మండి",
    "Vijayawada Mandi": "విజయవాడ మండి",
    "Mandi": "మండి",
    "per quintal": "క్వింటాల్‌కి",
    "Quintal": "క్వింటాల్",
    "Rising": "పెరుగుతోంది",
    "Falling": "తగ్గుతోంది",
    "Stable": "స్థిరంగా ఉంది",
    "Weekly": "వారానికి",
    "Monthly": "నెలవారీ",
    "Highly Compatible with local soil pH": "స్థానిక నేల పిహెచ్‌కి బాగా అనుకూలంగా ఉంది",
    "Highly compatible with local soil pH": "స్థానిక నేల పిహెచ్‌కి బాగా అనుకూలంగా ఉంది",
    "Medium": "మధ్యస్థం",
    "Low": "తక్కువ",
    "High": "ఎక్కువ",
    "Perfect regional climate": "అనుకూల ప్రాంతీయ వాతావరణం",
    "None observed": "ఏమీ లేదు",
    "Very High": "చాలా ఎక్కువ",
    "Urea, DAP, MOP (120:60:40 kg/ha)": "యూరియా, డిఎపి, ఎంఓపి (120:60:40 కిలోలు/హెక్టారు)",
    "Blast, Stem Borer": "అగ్గి తెగులు, కాండం తొలిచే పురుగు",
    "Nitrogen, Zinc (100:50:30 kg/ha)": "నత్రజని, జింక్ (100:50:30 కిలోలు/హెక్టారు)",
    "Fall Armyworm": "కత్తెర పురుగు",
    "Gypsum, SSP": "జిప్సం, సింగిల్ సూపర్ ఫాస్ఫేట్",
    "Tikka Leaf Spot": "టిక్కా ఆకుమచ్చ తెగులు",
    "DAP, Potash, Urea": "డిఎపి, పొటాష్, యూరియా",
    "Whitefly, Bollworm": "తెల్లదోమ, కాయతొలిచే పురుగు",
    "Government market data": "ప్రభుత్వ మార్కెట్ డేటా",
    "Official daily price": "అధికారిక రోజువారీ ధర",
    "Latest available": "చివరిగా అందుబాటులో ఉన్నది",
    "Official daily prices loaded": "అధికారిక రోజువారీ ధరలు లోడ్ చేయబద్ధాయి",
    "Last verified official prices": "చివరిగా సరిచూసిన అధికారిక ధరలు",
    "Official data unavailable": "అధికారిక సమాచారం అందుబాటులో లేదు",
    "No current official records found for this crop.": "ఈ పంటకు సంబంధించి ప్రస్తుత అధికారిక రికార్డులు కనుగొనబడలేదు.",
    "Live feed temporarily unavailable. Showing real historical market records.": "లైవ్ ఫీడ్ తాత్కాలికంగా అందుబాటులో లేదు. నిజమైన చారిత్రక మార్కెట్ రికార్డులను చూపుతోంది.",
    "Official mandi prices are temporarily unavailable. Please try again shortly.": "అధికారిక మండి ధరలు తాత్కాలికంగా అందుబాటులో లేవు. దయచేసి కాసేపటి తర్వాత మళ్ళీ ప్రయత్నించండి.",
    "Mandi Market Insights": "మండి మార్కెట్ విశ్లేషణ",
    "30-Day Historical Mandi Price Trend": "30 రోజుల చారిత్రక మండి ధరల ధోరణి",
    "Tomato": "టమోటా",
    "Potato": "బంగాళాదుంప",
    "Grape": "ద్రాక్ష",
    "Apple": "ఆపిల్",
    "Paddy(Dhan)(Common)": "వరి (ధాన్యం) (సాధారణం)",
    "Paddy(Dhan)(Common) — B P T": "వరి (ధాన్యం) (BPT రకం)",
    "Paddy(Dhan)(Common) — MTU-1010": "వరి (ధాన్యం) (MTU-1010 రకం)",
    "Paddy(Dhan)(Common) — Common": "వరి (ధాన్యం) (సాధారణం)",
    "Paddy(Dhan)(Common) — 1001": "వరి (ధాన్యం) (1001 రకం)",
    "Atmakur(SPS)": "ఆత్మకూరు (SPS)",
    "Rapur": "రాపూరు",
    "Gudur": "గూడూరు",
    "Official mandi prices are taking longer than usual. Please try again in a few minutes.": "అధికారిక మండి ధరల లోడ్ కావడానికి సాధారణం కంటే ఎక్కువ సమయం పడుతోంది. దయచేసి కొన్ని నిమిషాల తర్వాత మళ్లీ ప్రయత్నించండి."
  };
  
  let translated = String(term);
  for (const [en, te] of Object.entries(mappings)) {
    const escaped = en.replace(/[-\/\\^$*+?.()|[\]{}]/g, '\\$&');
    const pattern = /^[a-z0-9\s]+$/i.test(en) ? `\\b${escaped}\\b` : escaped;
    const regex = new RegExp(pattern, 'gi');
    translated = translated.replace(regex, te);
  }
  return translated;
}

// Chart Instances
let marketTrendChartInstance = null;
let mandiForecastChartInstance = null;
let profitTrendChartInstance = null;
let rainHistoryChartInstance = null;
let yieldTrendChartInstance = null;

// ---------- BILINGUAL TRANSLATION DICTIONARIES ----------
const TRANSLATIONS = {
  en: {
    app_title: "A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity",
    app_subtitle: "Bilingual Smart Agricultural Advisory",
    nav_home: "Home",
    nav_dashboard: "Dashboard",
    nav_advisor: "Crop Advisor",
    nav_market: "Mandi Market",
    nav_doctor: "Crop Doctor",
    nav_ivr: "IVR Helpline",
    nav_extension: "Services",
    nav_analytics: "Analytics",
    btn_sos: "SOS Help",
    hero_title: "A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity",
    hero_desc: "Optimize yields, diagnose diseases in under 2 seconds, consult bilingual voice assistants, and get real-time mandi weather predictions customized for your fields.",
    btn_register: "Get Registered Profile",
    btn_try_demo: "Try Web Demo",
    feat_voice_title: "Voice AI Assistant",
    feat_voice_desc: "Speak naturally in English or Telugu to receive crop advisory solutions.",
    feat_weather_title: "Climate Warnings",
    feat_weather_desc: "Receive dry-spell hazards, rain forecasts, and cyclone warnings.",
    feat_doctor_title: "Doctor Crop Diagnosis",
    feat_doctor_desc: "Upload leaf photos to identify infections and retrieve organic therapies.",
    reg_header: "Farmer Registration Portal",
    reg_hint: "Setup your profile to customize weather warnings, mandi price alerts, and crop recommendation scores.",
    form_name: "Full Name",
    form_phone: "Mobile Number",
    form_age: "Age",
    form_gender: "Gender",
    form_state: "State",
    form_district: "District",
    form_mandal: "Mandal",
    form_village: "Village",
    form_pin: "PIN Code",
    form_acres: "Land Size (Acres)",
    form_soil: "Soil Type",
    form_water: "Water Source",
    form_crop: "Current Crop",
    btn_save_profile: "Create Profile & Enter Dashboard",
    btn_ask_kisan_alert: "Ask Kisan Alert",
    btn_sos_emergency: "SOS Emergency",
    btn_edit_profile: "Edit Farm Profile",
    farm_health_title: "AI Farm Health Score",
    dash_weather: "Weather Forecast",
    dash_crop_status: "Crop Health Status",
    dash_alerts: "Personalized Climate Alerts",
    dash_mandi: "Live Market Mandi Prices",
    result_title: "Advisory Diagnosis Report",
    extraction_title: "Live AI Parameter Extractor",
    extraction_hint: "As the farmer presses keys, the IVR state machine automatically updates your profile variables in the database:",
    transcript_log: "Call Dialogue Log",
    
    // Weather Details
    w_feels_like: "Feels Like",
    w_humidity: "Humidity",
    w_wind_speed: "Wind Speed",
    w_wind_dir: "Wind Dir",
    w_uv_index: "UV Index",
    w_visibility: "Visibility",
    w_pressure: "Pressure",
    w_rain_prob: "Rain Prob",
    w_sunrise: "Sunrise",
    w_sunset: "Sunset",

    // Crop Health Details
    c_crop: "Crop",
    c_growth_stage: "Growth Stage",
    c_est_yield: "Estimated Yield",

    // Mandi Table Headers
    th_mandi_crop: "Crop",
    th_mandi_price: "Current Price",
    th_mandi_trend: "30-Day Trend",
    th_mandi_market: "Market Location",

    // Crop Advisor Summary Headers
    adv_title: "🌾 AI Comparative Crop Advisor Summary",
    adv_desc: "Detailed matrix analysis of selected crops compared under your farm's properties.",
    th_comp_crop: "Crop",
    th_comp_score: "Suitability Score",
    th_comp_soil: "Soil Compatibility",
    th_comp_water: "Water Requirement",
    th_comp_climate: "Climate Suitability",
    th_comp_invest: "Est. Investment",
    th_comp_yield: "Est. Yield",
    th_comp_revenue: "Expected Revenue",
    th_comp_profit: "Expected Profit",
    th_comp_risk: "Disease Risk",
    th_comp_demand: "Market Demand",
    th_comp_price: "Nearby Mandi Price",
    best_crop_choice: "Best Crop Choice",

    // Profit Calculator Headers
    calc_title: "AI Profit Calculator",
    calc_desc: "Estimate costs and profit yields dynamically depending on land specifications.",

    // Doctor Crop Diagnosis
    doctor_photo_title: "Doctor Crop Diagnosis",
    doctor_photo_desc: "Upload a leaf image of your infected crop and record a voice description to get diagnosis remedies.",
    click_to_upload: "Click here to upload leaf photo",
    no_file_selected: "No file selected",
    voice_symptom_title: "Voice Symptom Description",
    btn_start_record: "Start Record",
    btn_stop_record: "Stop",
    btn_diagnose_crop: "Diagnose Crop Health",
    diagnosis_prompt: "Upload an infected leaf photo to trigger the AI doctor diagnosis recommendations.",

    // Login Portal Card
    login_title: "Farmer Login / Registration",
    login_desc: "Enter your mobile number to log in. For new profiles, please also enter your name and location.",
    lbl_phone_req: "Mobile Number (Required)",
    lbl_location_new: "Farm Location (New Users Only)",
    btn_detect_gps: "Detect GPS",
    btn_enter_dashboard: "Enter Dashboard",

    // Crop Advisor Panel Elements
    adv_panel_desc: "Compare soil compatibility and forecast estimated profits to choose the optimal crop before sowing.",
    adv_select_title: "Select Crops of Interest to Compare",
    adv_select_desc: "Choose 3 to 5 crops you are interested in growing. The AI will evaluate coordinates soil composition, pH indexes, rainfall metrics, and mandi rates to find your optimal crop choice.",
    crop_rice: "Rice (Paddy)",
    crop_groundnut: "Groundnut",
    crop_maize: "Maize (Corn)",
    crop_cotton: "Cotton",
    crop_tomato: "Tomato",
    crop_wheat: "Wheat",
    btn_compare_crops: "Compare Selected Crops",
    
    // Profit Calculator additions
    lbl_select_land: "Select Land Size (Acres)",
    lbl_select_season: "Select Season",
    opt_kharif: "Kharif (Monsoon)",
    opt_rabi: "Rabi (Winter)",
    opt_zaid: "Zaid (Summer)",
    btn_calculate_profit: "Calculate Profit",
    th_crop_option: "Crop Option",
    th_est_cost: "Est. Cost",
    th_expected_yield: "Expected Yield",
    th_expected_revenue: "Expected Revenue",
    th_net_profit: "Net Profit",
    th_profit_margin: "Profit Margin",
    crop_rice_label: "Rice (Paddy)",
    crop_groundnut_label: "Groundnut",
    unit_quintals: "Quintals",
    
    // Chatbot additions
    chat_title: "Crop Decision Support AI Assistant (English & తెలుగు)",
    chat_status: "Online 24/7",
    chat_welcome: "Hello! I am the AI Assistant for A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity. Ask me anything about crop selection, soil, water management, weather alerts, or market prices!",
    chat_placeholder: "Type a message...",
    placeholder_name: "Enter Full Name",
    placeholder_phone: "e.g. +91XXXXXXXXXX",
    
    // SOS Modal additions
    sos_title: "Crop Decision Support SOS Portal",
    sos_desc: "Your registered location details will be sent with the SOS alert.",
    sos_lbl_curr_loc: "Current Location:",
    sos_detecting_gps: "Detecting GPS...",
    sos_lbl_coords: "Coordinates:",
    sos_select_event: "Select Emergency Event Type",
    sos_opt_pest: "🐛 Severe Pest Outbreak / Locust Attack",
    sos_opt_flood: "🌊 Flash Flood / Waterlogging",
    sos_opt_cyclone: "🌪️ Cyclone / Wind Damage",
    sos_opt_drought: "☀️ Severe Drought / Crop Wilting",
    sos_helplines: "Emergency Regional Helplines",
    btn_broadcast_sos: "Broadcast SOS GPS Alert",
    btn_trigger_sos_call: "Trigger Voice Call & SMS Alert to My Number",
    market_subtitle: "Track mandi prices, compare market rates, and monitor price trends.",
    market_card_title: "Latest Official Mandi Prices",
    market_live_link: "🔗 View Official Live Mandi Data →",
    market_trend_title: "30-Day Historical Mandi Price Trend",
    market_trend_notice: "Official 30-day price history is not currently available.",
    th_market: "Market",
    th_commodity: "Commodity",
    th_min_price: "Minimum Price",
    th_max_price: "Maximum Price",
    th_modal_price: "Modal Price",
    th_reported_date: "Reported Date",
    th_source: "Source",
    awaiting_data_title: "Awaiting official price data",
    awaiting_data_desc: "Loading official mandi prices for your crop and saved location.",
    mandi_insights_title: "Mandi Market Insights",
    ext_title: "Agriculture Extension Services",
    ext_desc: "Access active government welfare subsidies and check nearby Rythu Seva Kendras (RSK).",
    ext_schemes: "Personalized Government Schemes",
    ext_centers: "Nearby RSK & Seeds Centers",
    placeholder_search_schemes: "Search schemes by keyword...",
    placeholder_search_centers: "Search centers by name or service...",
    doctor_model_label: "Diagnostic Model",
    model_vit_btn: "ViT (ONNX + Attention)",
    model_cnn_btn: "CNN Baseline (Browser TF.js)",
    doctor_model_hint: "ViT runs on Flask (ONNX) and generates an attention map. CNN Baseline runs locally in your browser.",
    forecast_card_title: "Mandi Price Forecast & Best Time to Sell (Estimate)",
    forecast_horizon_lbl: "Horizon:",
    best_sell_title: "Best Time to Sell (Estimate Only)",
    dash_disease_risk_title: "Weather-Based Disease Risk Alerts",
    btn_send_disease_sms: "Send High-Risk SMS"
  },
  te: {
    app_title: "పంట ఎంపిక మరియు వ్యవసాయ ఉత్పాదకతను మెరుగుపరిచే బహుళ-కారక నిర్ణయ సహాయ వేదిక",
    app_subtitle: "ద్విభాషా స్మార్ట్ వ్యవసాయ సలహా వేదిక",
    nav_home: "హోమ్",
    nav_dashboard: "డ్యాష్‌బోర్డ్",
    nav_advisor: "పంట సలహాదారు",
    nav_market: "మండి మార్కెట్",
    nav_doctor: "పంట వైద్యుడు",
    nav_ivr: "హెల్ప్‌లైన్",
    nav_extension: "సేవలు",
    nav_analytics: "విశ్లేషణలు",
    btn_sos: "సహాయం",
    hero_title: "పంట ఎంపిక మరియు వ్యవసాయ ఉత్పాదకతను మెరుగుపరిచే బహుళ-కారక నిర్ణయ సహాయ వేదిక",
    hero_desc: "పంట దిగుబడిని పెంచుకోండి, 2 సెకన్లలో వ్యాధి నిర్ధారణ చేయండి, ద్విభాషా వాయిస్ సహాయకులతో మాట్లాడండి మరియు రియల్ టైమ్ మండి ధరలను పొందండి.",
    btn_register: "నమోదు చేసుకోండి",
    btn_try_demo: "వెబ్ డెమో",
    feat_voice_title: "వాయిస్ సహాయకురాలు",
    feat_voice_desc: "ఇంగ్లీష్ లేదా తెలుగులో సులభంగా మాట్లాడి పంట సలహాలు పొందండి.",
    feat_weather_title: "వాతావరణ హెచ్చరికలు",
    feat_weather_desc: "వర్షాలు, తుఫానులు మరియు వాతావరణ మార్పుల హెచ్చరికలు పొందండి.",
    feat_doctor_title: "పంట వ్యాధి నిర్ధారణ",
    feat_doctor_desc: "పంట ఆకు ఫోటోను అప్‌లోడ్ చేసి క్షణాల్లో నివారణ చర్యలు తెలుసుకోండి.",
    reg_header: "రైతు ప్రొఫైల్ నమోదు",
    reg_hint: "మీ ప్రొఫైల్ నమోదు చేసుకోవడం ద్వారా వాతావరణం మరియు మండి ధరలను ఎప్పటికప్పుడు తెలుసుకోండి.",
    form_name: "పూర్తి పేరు",
    form_phone: "మొబైల్ సంఖ్య",
    form_age: "వయస్సు",
    form_gender: "లింగం",
    form_state: "రాష్ట్రం",
    form_district: "జిల్లా",
    form_mandal: "మండలం",
    form_village: "గ్రామం",
    form_pin: "పిన్ కోడ్",
    form_acres: "భూమి పరిమాణం (ఎకరాలు)",
    form_soil: "నేల రకం",
    form_water: "నీటి వనరు",
    form_crop: "ప్రస్తుత పంట",
    btn_save_profile: "ప్రొఫైల్ సృష్టించండి",
    btn_ask_kisan_alert: "కిసాన్ అలర్ట్‌ను అడగండి",
    btn_sos_emergency: "SOS అత్యవసర సహాయం",
    btn_edit_profile: "ప్రొఫైల్ మార్చండి",
    farm_health_title: "AI పంట ఆరోగ్య స్కోరు",
    dash_weather: "వాతావరణ సూచన",
    dash_crop_status: "పంట ఆరోగ్య పరిస్థితి",
    dash_alerts: "వ్యక్తిగత హెచ్చరికలు",
    dash_mandi: "మండి మార్కెట్ ధరలు",
    result_title: "పంట చికిత్స నివేదిక",
    extraction_title: "లైవ్ AI పారామీటర్ ఎక్స్‌ట్రాక్టర్",
    extraction_hint: "రైతు కీప్యాడ్ నొక్కుతుంటే, IVR సిస్టమ్ ఆటోమేటిక్‌గా ప్రొఫైల్ వివరాలను అప్‌డేట్ చేస్తుంది:",
    transcript_log: "కాల్ సంభాషణ వివరాలు",
    
    // Weather Details
    w_feels_like: "శరీరానికి అనిపించే ఉష్ణోగ్రత",
    w_humidity: "గాలిలో తేమ",
    w_wind_speed: "గాలి వేగం",
    w_wind_dir: "గాలి దిశ",
    w_uv_index: "UV ఇండెక్స్",
    w_visibility: "దృశ్యమానత",
    w_pressure: "పీడనం",
    w_rain_prob: "వర్షం పడే అవకాశం",
    w_sunrise: "సూర్యోదయం",
    w_sunset: "సూర్యాస్తమయం",

    // Crop Health Details
    c_crop: "పంట",
    c_growth_stage: "పెరుగుదల దశ",
    c_est_yield: "అంచనా దిగుబడి",

    // Mandi Table Headers
    th_mandi_crop: "పంట",
    th_mandi_price: "ప్రస్తుత ధర",
    th_mandi_trend: "30 రోజుల ట్రెండ్",
    th_mandi_market: "మార్కెట్ స్థానం",

    // Crop Advisor Summary Headers
    adv_title: "🌾 AI తులనాత్మక పంట సలహాదారు సారాంశం",
    adv_desc: "మీ పొలం పరిస్థితుల ఆధారంగా ఎంచుకున్న పంటల వివరణాత్మక పోలిక విశ్లేషణ.",
    th_comp_crop: "పంట",
    th_comp_score: "అనుకూలత స్కోరు",
    th_comp_soil: "నేల అనుకూలత",
    th_comp_water: "నీటి అవసరం",
    th_comp_climate: "వాతావరణ అనుకూలత",
    th_comp_invest: "అంచనా పెట్టుబడి",
    th_comp_yield: "అంచనా దిగుబడి",
    th_comp_revenue: "ఆశించిన ఆదాయం",
    th_comp_profit: "ఆశించిన లాభం",
    th_comp_risk: "వ్యాధి ముప్పు",
    th_comp_demand: "మార్కెట్ డిమాండ్",
    th_comp_price: "సమీప మండి ధర",
    best_crop_choice: "ఉత్తమ పంట ఎంపిక",

    // Profit Calculator Headers
    calc_title: "AI లాభాల గణన",
    calc_desc: "భూమి వివరాల ఆధారంగా ఖర్చులు మరియు లాభాలను అంచనా వేయండి.",

    // Doctor Crop Diagnosis
    doctor_photo_title: "పంట వ్యాధి నిర్ధారణ (క్రాప్ డాక్టర్)",
    doctor_photo_desc: "నివారణ మార్గాలను పొందడానికి మీ సోకిన పంట యొక్క ఆకు చిత్రాన్ని అప్‌లోడ్ చేయండి మరియు వాయిస్ వివరణను రికార్డ్ చేయండి.",
    click_to_upload: "ఆకు ఫోటోను అప్‌లోడ్ చేయడానికి ఇక్కడ క్లిక్ చేయండి",
    no_file_selected: "ఫైల్ ఏదీ ఎంచుకోలేదు",
    voice_symptom_title: "వాయిస్ ద్వారా తెగులు లక్షణాల వివరణ",
    btn_start_record: "రికార్డింగ్ ప్రారంభించండి",
    btn_stop_record: "ఆపండి",
    btn_diagnose_crop: "పంట ఆరోగ్యాన్ని నిర్ధారించండి",
    diagnosis_prompt: "AI డాక్టర్ నిర్ధారణ సిఫార్సులను పొందడానికి సోకిన ఆకు ఫోటోను అప్‌లోడ్ చేయండి.",

    // Login Portal Card
    login_title: "రైతు లాగిన్ / నమోదు",
    login_desc: "లాగిన్ అవ్వడానికి మీ మొబైల్ సంఖ్యను నమోదు చేయండి. కొత్త ప్రొఫైల్స్ కోసం, దయచేసి మీ పేరు మరియు నివాస స్థలాన్ని కూడా నమోదు చేయండి.",
    lbl_phone_req: "మొబైల్ సంఖ్య (తప్పనిసరి)",
    lbl_location_new: "పొలం నివాస స్థలం (కొత్త వినియోగదారులు మాత్రమే)",
    btn_detect_gps: "GPS గుర్తించు",
    btn_enter_dashboard: "డ్యాష్‌బోర్డ్‌లోకి ప్రవేశించండి",

    // Crop Advisor Panel Elements
    adv_panel_desc: "విత్తనాలు నాటడానికి ముందు సరైన పంటను ఎంచుకోవడానికి నేల అనుకూలతను పోల్చండి మరియు అంచనా వేసిన లాభాలను అంచనా వేయండి.",
    adv_select_title: "పోల్చడానికి ఆసక్తి ఉన్న పంటలను ఎంచుకోండి",
    adv_select_desc: "మీరు పండించాలనుకునే 3 నుండి 5 పంటలను ఎంచుకోండి. మీ స్థానిక నేల రకం, పిహెచ్ ఇండెక్స్, వర్షపాతం మరియు మండి ధరలను అంచనా వేసి AI మీకు సరైన పంటను ఎంపిక చేస్తుంది.",
    crop_rice: "వరి (ప్యాడీ)",
    crop_groundnut: "వేరుశనగ",
    crop_maize: "మొక్కజొన్న (కార్న్)",
    crop_cotton: "పత్తి",
    crop_tomato: "టమోటా",
    crop_wheat: "గోధుమ",
    btn_compare_crops: "ఎంచుకున్న పంటలను పోల్చండి",
    
    // Profit Calculator additions
    lbl_select_land: "భూమి పరిమాణం ఎంచుకోండి (ఎకరాలు)",
    lbl_select_season: "పంట కాలాన్ని (సీజన్) ఎంచుకోండి",
    opt_kharif: "ఖరీఫ్ (వర్షాకాలం)",
    opt_rabi: "రబీ (చలికాలం)",
    opt_zaid: "జైద్ (వేసవి కాలం)",
    btn_calculate_profit: "లాభాన్ని లెక్కించండి",
    th_crop_option: "పంట ఎంపిక",
    th_est_cost: "అంచనా వ్యయం",
    th_expected_yield: "ఆశించిన దిగుబడి",
    th_expected_revenue: "ఆశించిన ఆదాయం",
    th_net_profit: "నికర లాభం",
    th_profit_margin: "లాభాల శాతం",
    crop_rice_label: "వరి (ప్యాడీ)",
    crop_groundnut_label: "వేరుశనగ",
    unit_quintals: "క్వింటాళ్లు",
    
    // Chatbot additions
    chat_title: "పంట నిర్ణయ సహాయ ద్విభాషా AI సహాయకుడు (English & తెలుగు)",
    chat_status: "ఆన్‌లైన్ 24/7",
    chat_welcome: "నమస్కారం! నేను పంట ఎంపిక మరియు వ్యవసాయ ఉత్పాదకత నిర్ణయ సహాయ AIని. పంట ఎంపిక, నేల, నీటి యాజమాన్యం, వాతావరణ హెచ్చరికలు లేదా మార్కెట్ ధరల గురించి నన్ను ఏదైనా అడగండి!",
    chat_placeholder: "సందేశాన్ని టైప్ చేయండి...",
    placeholder_name: "పూర్తి పేరు నమోదు చేయండి",
    placeholder_phone: "ఉదా. +91XXXXXXXXXX",
    
    // SOS Modal additions
    sos_title: "అత్యవసర వ్యవసాయ SOS పోర్టల్",
    sos_desc: "మీ రిజిస్టర్డ్ నివాస స్థలం వివరాలు SOS అత్యవసర అలర్ట్‌తో పంపబడతాయి.",
    sos_lbl_curr_loc: "ప్రస్తుత నివాస స్థలం:",
    sos_detecting_gps: "GPS గుర్తిస్తోంది...",
    sos_lbl_coords: "అక్షాంశ రేఖాంశాలు:",
    sos_select_event: "అత్యవసర సంఘటన రకాన్ని ఎంచుకోండి",
    sos_opt_pest: "🐛 తీవ్రమైన తెగుళ్లు / మిడతల దాడి",
    sos_opt_flood: "🌊 హఠాత్తు వరదలు / నీటి ముంపు",
    sos_opt_cyclone: "🌪️ తుఫాను / ఈదురుగాలుల నష్టం",
    sos_opt_drought: "☀️ తీవ్రమైన కరవు / పంట ఎండిపోవడం",
    sos_helplines: "అత్యవసర ప్రాంతీయ హెల్ప్‌లైన్లు",
    btn_broadcast_sos: "SOS GPS అలర్ట్‌ను ప్రసారం చేయండి",
    btn_trigger_sos_call: "నా నంబర్‌కు వాయిస్ కాల్ & SMS అలర్ట్‌ను పంపండి",
    market_subtitle: "మండి ధరలను ట్రాక్ చేయండి, మార్కెట్ రేట్లను పోల్చండి మరియు ధరల ధోరణులను పర్యవేక్షించండి.",
    market_card_title: "తాజా అధికారిక మండి ధరలు",
    market_live_link: "🔗 అధికారిక ప్రత్యక్ష మండి డేటాను చూడండి →",
    market_trend_title: "30-Day Historical Mandi Price Trend",
    market_trend_notice: "అధికారిక 30 రోజుల ధరల చరిత్ర ప్రస్తుతం అందుబాటులో లేదు.",
    th_market: "మార్కెట్",
    th_commodity: "కమోడిటీ",
    th_min_price: "కనీస ధర",
    th_max_price: "గరిష్ట ధర",
    th_modal_price: "సగటు ధర",
    th_reported_date: "నివేదించిన తేదీ",
    th_source: "మూలం",
    awaiting_data_title: "అధికారిక ధరల సమాచారం కోసం వేచి ఉంది",
    awaiting_data_desc: "మీ పంట మరియు సేవ్ చేసిన ప్రదేశానికి సంబంధించిన అధికారిక మండి ధరలను లోడ్ చేస్తోంది.",
    mandi_insights_title: "మండి మార్కెట్ విశేష్లణ",
    ext_title: "వ్యవసాయ విస్తరణ సేవలు",
    ext_desc: "ప్రభుత్వ సంక్షేమ పథకాలను చూడండి మరియు సమీపంలోని రైతు సేవా కేంద్రాలను (RSK) తెలుసుకోండి.",
    ext_schemes: "వ్యక్తిగతీకరించిన ప్రభుత్వ పథకాలు",
    ext_centers: "సమీప రైతు సేవా కేంద్రాలు (RSK) & విత్తన కేంద్రాలు",
    placeholder_search_schemes: "కీవర్డ్ ద్వారా పథకాలను శోధించండి...",
    placeholder_search_centers: "పేరు లేదా సేవ ద్వారా కేంద్రాలను శోధించండి...",
    doctor_model_label: "నిర్ధారణ మోడల్",
    model_vit_btn: "ViT (ONNX + అటెన్షన్)",
    model_cnn_btn: "CNN బేస్‌లైన్ (బ్రౌజర్ TF.js)",
    doctor_model_hint: "ViT ఫ్లాస్క్ (ONNX) లో నడిచి అటెన్షన్ మ్యాప్‌ను చూపిస్తుంది. CNN బేస్‌లైన్ బ్రౌజర్‌లో నడుస్తుంది.",
    forecast_card_title: "మండి ధరల అంచనా & అమ్మడానికి ఉత్తమ సమయం (అంచనా)",
    forecast_horizon_lbl: "కాలపరిమితి:",
    best_sell_title: "అమ్మడానికి ఉత్తమ సమయం (అంచనా మాత్రమే)",
    dash_disease_risk_title: "వాతావరణ ఆధారిత తెగులు ముప్పు హెచ్చరికలు",
    btn_send_disease_sms: "అధిక ముప్పు SMS పంపండి"
  }
};

// ---------- PAGE NAVIGATION & TAB SYSTEM ----------
document.querySelectorAll(".nav-link").forEach(link => {
  link.addEventListener("click", (e) => {
    e.preventDefault();
    const targetTab = link.dataset.tab;
    if (!registeredFarmer && targetTab !== "landing" && targetTab !== "ivr") {
      switchTab("landing");
      const regSec = document.getElementById("register-section");
      if (regSec) regSec.scrollIntoView({ behavior: "smooth" });
      const phoneInput = document.getElementById("auth-phone-input");
      if (phoneInput) phoneInput.focus();
      return;
    }
    switchTab(targetTab);
  });
});

function switchTab(tabId) {
  document.querySelectorAll(".nav-link").forEach(lnk => {
    lnk.classList.toggle("active", lnk.dataset.tab === tabId);
  });

  document.querySelectorAll(".tab-panel").forEach(panel => {
    panel.classList.toggle("active", panel.id === `panel-${tabId}`);
  });

  if (tabId === "market") {
    setTimeout(() => {
      syncMandiFiltersWithProfile(registeredFarmer);
      const lat = registeredFarmer ? registeredFarmer.latitude : (detectedLat || 14.4426);
      const lon = registeredFarmer ? registeredFarmer.longitude : (detectedLon || 79.9865);
      const marketSel = document.getElementById("filter-mandi-market");
      const commSel = document.getElementById("filter-mandi-commodity");
      const selectedMarket = marketSel && marketSel.value !== "All" ? marketSel.value : "";
      const selectedCrop = commSel && commSel.value !== "All" ? commSel.value : (registeredFarmer?.crop_type || "All");
      loadMandiMarketData(
        selectedCrop,
        lat,
        lon,
        registeredFarmer ? (registeredFarmer.location || "") : "",
        selectedMarket || (registeredFarmer?.district || ""),
        selectedMarket
      );
      loadMandiForecast(selectedCrop === "All" ? (registeredFarmer?.crop_type || "Rice") : selectedCrop);
    }, 100);
  } else if (tabId === "analytics") {
    setTimeout(toggleAnalyticsState, 100);
  } else if (tabId === "advisor") {
    syncAdvisorInputsFromProfile(registeredFarmer);
    setTimeout(async () => {
      await loadAuthoritativeFarmerContext();
      const acresNow = parseFloat(document.getElementById("calc-acres")?.value) || parseFloat(registeredFarmer?.land_size_acres);
      if (acresNow > 0) {
        document.getElementById("calculateProfitBtn")?.click();
      }
    }, 50);
  }
}

document.getElementById("heroRegisterBtn").addEventListener("click", (e) => {
  e.preventDefault();
  document.getElementById("register-section").scrollIntoView({ behavior: "smooth" });
});

document.getElementById("heroDemoBtn").addEventListener("click", (e) => {
  e.preventDefault();
  switchTab("ivr");
});

// ---------- BILINGUAL TRANSLATION STATE ----------
const langToggleBtn = document.getElementById("langToggleBtn");
langToggleBtn.addEventListener("click", () => {
  currentLang = currentLang === "en" ? "te" : "en";
  updateLanguageUI();
  if (typeof refreshVitAvailabilityBanner === "function") {
    refreshVitAvailabilityBanner();
  }
  if (typeof lastDoctorDiagnosis !== "undefined" && lastDoctorDiagnosis) {
    if (lastDoctorDiagnosis.imageFile) {
      triggerCropDoctorDiagnosis();
    } else if (lastDoctorDiagnosis.data) {
      renderDoctorDiagnosisReport(lastDoctorDiagnosis.data, null);
    }
  }
  if (registeredFarmer) {
    updateDashboardWithProfile(registeredFarmer);
    loadMandiForecast();
  } else {
    const lat = detectedLat || 14.4426;
    const lon = detectedLon || 79.9865;
    fetchWeatherForCoordinates(lat, lon);
    loadWeatherDiseaseRisk(lat, lon, "", "");
    loadMandiForecast();
  }
});

function updateLanguageUI() {
  const trans = TRANSLATIONS[currentLang];
  
  document.querySelectorAll("[data-translate-key]").forEach(elem => {
    const key = elem.getAttribute("data-translate-key");
    if (trans[key]) {
      if (elem.tagName === "INPUT" || elem.tagName === "TEXTAREA") {
        elem.placeholder = trans[key];
      } else {
        const textSpan = elem.querySelector("span");
        if (textSpan) {
          textSpan.textContent = trans[key];
        } else {
          elem.textContent = trans[key];
        }
      }
    }
  });

  document.querySelectorAll(".nav-menu a").forEach(link => {
    const tabName = link.dataset.tab;
    const key = `nav_${tabName}`;
    const span = link.querySelector("span");
    if (span && trans[key]) {
      span.textContent = trans[key];
    }
  });

  const forecastHeading = document.getElementById("weather-forecast-title-heading");
  if (forecastHeading) {
    forecastHeading.textContent = currentLang === "en" ? "7-Day Local Forecast" : "7-రోజుల స్థానిక వాతావరణ సూచన";
  }

  const langTextSpan = document.querySelector("#langToggleBtn span");
  if (langTextSpan) {
    langTextSpan.textContent = currentLang === "en" ? "తెలుగు (Telugu)" : "English";
  }

  const subTitleSpan = document.querySelector(".logo-text span");
  if (subTitleSpan) {
    subTitleSpan.textContent = trans["app_subtitle"];
  }

  // Translate login name input placeholder
  const nameInput = document.getElementById("auth-name-input");
  if (nameInput) {
    nameInput.placeholder = currentLang === "te" ? "ఉదా. ఝాన్సీ" : "e.g. Jhansi";
  }

  // Toggle sign out button display
  toggleSignOutButton();

  // Update dynamic greeting and dashboard crop stage/yield in selected language
  if (registeredFarmer) {
    updateDashboardWithProfile(registeredFarmer);
  } else {
    const greetElem = document.getElementById("dash-greeting");
    if (greetElem) {
      greetElem.textContent = currentLang === "te" ? "స్వాగతం, రైతు! 👋" : "Welcome, Farmer! 👋";
    }
  }
}

// ---------- LIGHT & SLATE DARK THEME ----------
const themeToggleBtn = document.getElementById("themeToggleBtn");
themeToggleBtn.addEventListener("click", () => {
  isDarkMode = !isDarkMode;
  document.body.classList.toggle("dark-theme", isDarkMode);
  themeToggleBtn.innerHTML = isDarkMode 
    ? `<i class="fa-solid fa-sun"></i>` 
    : `<i class="fa-solid fa-moon"></i>`;
});

// ---------- GPS DETECTION & REVERSE GEOCODING SERVICE ----------
async function reverseGeocode(lat, lon) {
  try {
    const res = await fetch(`${BACKEND_URL}/api/geocode/reverse?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
    if (res.ok) {
      const data = await res.json();
      if (data && (data.location || data.district || data.state)) {
        return data;
      }
    }
  } catch (e) {
    console.warn("Backend reverse geocode failed, trying direct Nominatim:", e);
  }
  try {
    const res = await fetch(`https://nominatim.openstreetmap.org/reverse?lat=${lat}&lon=${lon}&format=json&accept-language=en`);
    if (!res.ok) throw new Error("OSM Nominatim API error");
    const data = await res.json();
    if (data && data.address) {
      const addr = data.address;
      const state = addr.state || "Andhra Pradesh";
      const district = (addr.state_district || addr.county || addr.district || "").replace(/\s+district$/i, "").trim();
      const mandal = addr.suburb || addr.city_district || addr.municipality || "";
      const village = addr.village || addr.town || addr.city || addr.suburb || "";
      const parts = [];
      [village || mandal, district, state].forEach(p => {
        if (p && !parts.some(x => x.toLowerCase() === p.toLowerCase())) parts.push(p);
      });
      return {
        state,
        district,
        mandal,
        village,
        pin: addr.postcode || "",
        location: parts.join(", ")
      };
    }
  } catch (e) {
    console.error("OSM Nominatim Geocoding failed:", e);
  }
  return null;
}

function _applyGeoToRegistrationFields(geoResult) {
  if (!geoResult) return;
  detectedLocationName = geoResult.district || geoResult.village || geoResult.state || detectedLocationName;
  const setIf = (id, v) => { const el = document.getElementById(id); if (el && v) el.value = v; };
  setIf("reg-state", geoResult.state);
  setIf("reg-district", geoResult.district);
  setIf("reg-mandal", geoResult.mandal);
  setIf("reg-village", geoResult.village);
  setIf("reg-pin", geoResult.pin);
  const regStatus = document.getElementById("regGpsStatus");
  if (regStatus) {
    const locTxt = geoResult.location || [geoResult.district, geoResult.state].filter(Boolean).join(", ");
    regStatus.textContent = locTxt ? `✓ Detected: ${locTxt}` : "✓ GPS coordinates captured";
    regStatus.style.color = "#15803d";
  }
}

function _applyGeoToEditFields(geoResult, lat, lon) {
  const editLoc = document.getElementById("editLocation");
  const editLat = document.getElementById("editLatitude");
  const editLon = document.getElementById("editLongitude");
  const editDist = document.getElementById("editDistrict");
  const editMandal = document.getElementById("editMandal");
  const statusEl = document.getElementById("editGpsStatus");

  if (editLat && Number.isFinite(lat)) editLat.value = String(lat);
  if (editLon && Number.isFinite(lon)) editLon.value = String(lon);
  if (geoResult) {
    const locTxt = geoResult.location || [geoResult.village || geoResult.mandal, geoResult.district, geoResult.state].filter(Boolean).join(", ");
    if (editLoc && locTxt) editLoc.value = locTxt;
    if (editDist && geoResult.district) editDist.value = geoResult.district;
    if (editMandal && geoResult.mandal) editMandal.value = geoResult.mandal;
    if (statusEl) {
      statusEl.textContent = locTxt
        ? `✓ GPS detected: ${locTxt} (${Number(lat).toFixed(4)}, ${Number(lon).toFixed(4)})`
        : `✓ GPS coordinates captured (${Number(lat).toFixed(4)}, ${Number(lon).toFixed(4)})`;
      statusEl.style.color = "#15803d";
    }
  } else if (statusEl && Number.isFinite(lat)) {
    statusEl.textContent = `✓ GPS coordinates captured (${Number(lat).toFixed(4)}, ${Number(lon).toFixed(4)})`;
    statusEl.style.color = "#0369a1";
  }
}

function autoDetectGpsLocation({ target = "both", persistIfLoggedIn = false } = {}) {
  if (!navigator.geolocation) {
    const st = target === "edit" ? document.getElementById("editGpsStatus") : document.getElementById("regGpsStatus");
    if (st) { st.textContent = "GPS not supported by browser."; st.style.color = "#b91c1c"; }
    return;
  }
  const stEl = target === "edit" ? document.getElementById("editGpsStatus") : document.getElementById("regGpsStatus");
  if (stEl) { stEl.textContent = "Detecting GPS location…"; stEl.style.color = "#0369a1"; }

  navigator.geolocation.getCurrentPosition(async (position) => {
    detectedLat = position.coords.latitude;
    detectedLon = position.coords.longitude;
    const geoResult = await reverseGeocode(detectedLat, detectedLon);

    if (target === "reg" || target === "both") _applyGeoToRegistrationFields(geoResult);
    if (target === "edit" || target === "both") _applyGeoToEditFields(geoResult, detectedLat, detectedLon);

    if (!registeredFarmer) {
      fetchWeatherForCoordinates(detectedLat, detectedLon);
      return;
    }

    const curLoc = String(registeredFarmer.location || "").trim().toLowerCase();
    const locMissing = !curLoc || curLoc === "unknown" || curLoc === "not provided";
    const coordsMissing = registeredFarmer.latitude == null || registeredFarmer.longitude == null;

    if (persistIfLoggedIn && (locMissing || coordsMissing)) {
      const gpsLoc = (geoResult && (geoResult.location || [geoResult.district, geoResult.state].filter(Boolean).join(", "))) || registeredFarmer.location || "";
      const updatePayload = {
        ...registeredFarmer,
        latitude: detectedLat,
        longitude: detectedLon,
      };
      if (locMissing && gpsLoc && gpsLoc.toLowerCase() !== "unknown") {
        updatePayload.location = gpsLoc;
      }
      if (geoResult?.district && !registeredFarmer.district) updatePayload.district = geoResult.district;
      if (geoResult?.mandal && !registeredFarmer.mandal) updatePayload.mandal = geoResult.mandal;

      try {
        const res = await fetch(`${BACKEND_URL}/api/farmer-profile`, {
          method: "POST",
          headers: getFarmerAuthHeaders(),
          body: JSON.stringify(updatePayload)
        });
        if (res.ok) {
          const saved = await res.json();
          saveLocalProfile(saved);
          updateDashboardWithProfile(registeredFarmer);
          await loadAuthoritativeFarmerContext({ forceRefresh: true });
          return;
        }
      } catch (err) {
        console.warn("Auto-persisting GPS location failed:", err);
      }
    }
    updateDashboardWithProfile(registeredFarmer);
  }, () => {
    if (stEl) {
      stEl.textContent = "GPS permission denied or timed out. You can type your location manually.";
      stEl.style.color = "#b45309";
    }
  }, { timeout: 8000 });
}

document.getElementById("detectGpsBtn")?.addEventListener("click", () => {
  autoDetectGpsLocation({ target: "reg", persistIfLoggedIn: false });
});

document.getElementById("editDetectGpsBtn")?.addEventListener("click", () => {
  autoDetectGpsLocation({ target: "edit", persistIfLoggedIn: false });
});

// ---------- DIRECT PHONE LOGIN & SIGNUP TOGGLING ----------
document.getElementById("toggle-to-signup").addEventListener("click", (e) => {
  e.preventDefault();
  document.getElementById("auth-portal-box").style.display = "none";
  document.getElementById("farmerRegistrationForm").style.display = "block";
  if (!document.getElementById("reg-district")?.value) {
    autoDetectGpsLocation({ target: "reg", persistIfLoggedIn: false });
  }
});

document.getElementById("toggle-to-login").addEventListener("click", (e) => {
  e.preventDefault();
  document.getElementById("farmerRegistrationForm").style.display = "none";
  document.getElementById("auth-portal-box").style.display = "block";
});

document.getElementById("loginNoOtpBtn").addEventListener("click", async () => {
  const phone = document.getElementById("auth-phone-input").value.trim();
  const cleanPhone = normalizePhone(phone);
  if (cleanPhone.length !== 10) {
    alert("Please enter a valid mobile number.");
    return;
  }

  let profileToUse = null;

  try {
    const loginRes = await fetch(`${BACKEND_URL}/api/auth/login-no-otp`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ phone: cleanPhone })
    });
    if (loginRes.ok) {
      const loginData = await loginRes.json();
      if (loginData && loginData.profile) {
        profileToUse = { ...loginData.profile, farmer_token: loginData.farmer_token || "" };
      }
    }
  } catch (err) {
    console.warn("login-no-otp request failed, checking profile fallback:", err);
  }

  if (!profileToUse) {
    try {
      const res = await fetch(`${BACKEND_URL}/api/farmer-profile/${cleanPhone}`);
      if (res.ok) {
        profileToUse = await res.json();
      }
    } catch (err) {
      console.warn("Could not fetch profile from server, checking local fallback:", err);
    }
  }

  if (!profileToUse) {
    const allProfiles = JSON.parse(localStorage.getItem("krushakseva_all_profiles") || "{}");
    profileToUse = Object.values(allProfiles).find(
      p => normalizePhone(p && p.phone) === cleanPhone
    );
  }

  if (!profileToUse) {
    alert("Account not found. Please Sign Up first.");
    return;
  }

  saveLocalProfile(profileToUse);
  document.getElementById("auth-portal-box").style.display = "none";
  document.getElementById("farmerRegistrationForm").style.display = "none";
  updateDashboardWithProfile(registeredFarmer);
  await loadAuthoritativeFarmerContext({ forceRefresh: true });
  switchTab("dashboard");
  alert(`Welcome back, ${registeredFarmer.name || "Farmer"}!`);
});


// ---------- FARMER REGISTRATION & FIRESTORE PROFILE ----------
const registrationForm = document.getElementById("farmerRegistrationForm");
registrationForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  
  const phone = document.getElementById("reg-phone").value.trim();
  const name = document.getElementById("reg-name").value.trim();
  const stateVal = (document.getElementById("reg-state").value || "").trim();
  const districtVal = (document.getElementById("reg-district").value || "").trim();
  const mandalVal = (document.getElementById("reg-mandal").value || "").trim();
  const villageVal = (document.getElementById("reg-village").value || "").trim();
  const locParts = [];
  [villageVal || mandalVal, districtVal, stateVal].forEach(p => {
    if (p && !locParts.some(x => x.toLowerCase() === p.toLowerCase())) locParts.push(p);
  });
  const location = locParts.join(", ");
  if (!location) {
    alert(currentLang === "te" ? "దయచేసి Auto-detect GPS క్లిక్ చేయండి లేదా ప్రాంతం నమోదు చేయండి." : "Please click Auto-detect GPS or enter your District & State.");
    return;
  }
  const land_acres = parseFloat(document.getElementById("reg-acres").value);
  const crop = document.getElementById("reg-crop").value;
  const soil = document.getElementById("reg-soil").value;
  const water = document.getElementById("reg-water").value;
  const waterAvail = document.getElementById("reg-water-availability").value;
  const soilPhVal = parseFloat(document.getElementById("reg-soil-ph").value) || null;
  const consentChecked = Boolean(document.getElementById("reg-consent")?.checked);
  const optInChecked = Boolean(document.getElementById("reg-opt-in")?.checked);
  
  const payload = {
    phone: phone,
    name: name,
    location: location,
    district: districtVal,
    mandal: mandalVal,
    land_size_acres: Number.isFinite(land_acres) && land_acres > 0 ? land_acres : null,
    crop_type: crop,
    soil_type: soil,
    irrigation_method: water,
    water_availability: waterAvail,
    soil_ph: soilPhVal,
    preferred_language: typeof currentLang !== "undefined" ? currentLang : "en",
    consent: consentChecked,
    opt_in: consentChecked && optInChecked,
    latitude: detectedLat,
    longitude: detectedLon
  };

  try {
    const res = await fetch(`${BACKEND_URL}/api/farmer-profile`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    
    if (res.ok) {
      const profile = await res.json();
      saveLocalProfile(profile);
      updateDashboardWithProfile(registeredFarmer);
      await loadAuthoritativeFarmerContext({ forceRefresh: true });
      document.getElementById("auth-portal-box").style.display = "none";
      document.getElementById("farmerRegistrationForm").style.display = "none";
      switchTab("dashboard");
    } else {
      const data = await res.json();
      alert(data.error || "Error saving profile details to backend.");
    }
  } catch (err) {
    alert("Connection error when connecting to Flask profile DB: " + err.message);
  }
});

function updateDashboardWithProfile(profile) {
  const isTe = currentLang === "te";
  
  // Use dynamically translated Telugu name from backend profile, default to English or "Farmer" / "రైతు"
  const mappedName = isTe ? (profile.name_telugu || profile.name || "రైతు") : (profile.name || "Farmer");
  
  // Dynamic greeting translation
  document.getElementById("dash-greeting").textContent = isTe 
    ? `స్వాగతం, ${mappedName}! 👋` 
    : `Welcome, ${mappedName}! 👋`;
    
  document.getElementById("dash-sub").textContent = isTe 
    ? `నమోదైన నివాస స్థలం: ${profile.location}` 
    : `Location registered: ${profile.location}`;
    
  document.getElementById("dash-crop-name").textContent = translateMandiTerm(profile.crop_type || "Rice");
  
  // Do not present an invented crop stage or yield before a sowing date and
  // field observations have been recorded.
  const stageElem = document.getElementById("dash-crop-stage");
  if (stageElem) {
    stageElem.textContent = isTe ? "విత్తన తేదీ నమోదు కాలేదు" : "Sowing date not recorded";
  }
  const yieldElem = document.getElementById("dash-crop-yield");
  if (yieldElem) {
    yieldElem.textContent = isTe ? "ప్రమాద అంచనా లోడ్ అవుతోంది…" : "Loading risk assessment…";
  }
  
  let lat = profile.latitude || 14.4426;
  let lon = profile.longitude || 79.9865;
  
  document.getElementById("badge-name").textContent = mappedName;
  document.getElementById("badge-phone").textContent = profile.phone;
  
  // Toggle sign out button
  toggleSignOutButton();
  
  // Fetch real coordinates weather metrics
  fetchWeatherForCoordinates(lat, lon);
  loadWeatherDiseaseRisk(lat, lon, profile.crop_type || "", profile.phone || "");
  loadFarmRiskAssessment(profile, lat, lon);
  
  // Fetch location aware mandi rates (no silent Rice default when profile crop is unset)
  syncMandiFiltersWithProfile(profile, true);
  if (typeof syncAdvisorInputsFromProfile === "function") {
    syncAdvisorInputsFromProfile(profile);
  }
  if (profile.crop_type) {
    loadMandiMarketData(
      profile.crop_type,
      lat,
      lon,
      profile.location || "",
      profile.district || "",
      ""
    );
  } else {
    loadMandiMarketData("All", lat, lon, profile.location || "", profile.district || "", "");
  }
  
  // Toggle analytics view
  toggleAnalyticsState();
  
  // Render extension services & schemes dynamically based on profile
  renderExtensionServices();
}

const MOCK_MANDI_DATA = [
  { market: "Nellore", commodity: "Rice", min_price: 2100, max_price: 2400, modal_price: 2300, district: "Nellore", state: "Andhra Pradesh" },
  { market: "Nellore", commodity: "Groundnut", min_price: 6100, max_price: 6700, modal_price: 6500, district: "Nellore", state: "Andhra Pradesh" },
  { market: "Nellore", commodity: "Wheat", min_price: 2200, max_price: 2500, modal_price: 2400, district: "Nellore", state: "Andhra Pradesh" },
  { market: "Visakhapatnam", commodity: "Rice", min_price: 2000, max_price: 2300, modal_price: 2150, district: "Visakhapatnam", state: "Andhra Pradesh" },
  { market: "Visakhapatnam", commodity: "Maize", min_price: 1950, max_price: 2200, modal_price: 2100, district: "Visakhapatnam", state: "Andhra Pradesh" },
  { market: "Visakhapatnam", commodity: "Cotton", min_price: 6800, max_price: 7200, modal_price: 7000, district: "Visakhapatnam", state: "Andhra Pradesh" },
  { market: "Visakhapatnam", commodity: "Mustard", min_price: 5200, max_price: 5700, modal_price: 5500, district: "Visakhapatnam", state: "Andhra Pradesh" },
  { market: "Guntur", commodity: "Chilli", min_price: 14000, max_price: 16500, modal_price: 15500, district: "Guntur", state: "Andhra Pradesh" },
  { market: "Guntur", commodity: "Cotton", min_price: 6900, max_price: 7300, modal_price: 7100, district: "Guntur", state: "Andhra Pradesh" },
  { market: "Guntur", commodity: "Chickpea", min_price: 5000, max_price: 5600, modal_price: 5300, district: "Guntur", state: "Andhra Pradesh" },
  { market: "Vijayawada", commodity: "Tomato", min_price: 900, max_price: 1100, modal_price: 1000, district: "Krishna", state: "Andhra Pradesh" },
  { market: "Vijayawada", commodity: "Maize", min_price: 2000, max_price: 2250, modal_price: 2150, district: "Krishna", state: "Andhra Pradesh" },
  { market: "Vijayawada", commodity: "Potato", min_price: 1100, max_price: 1300, modal_price: 1200, district: "Krishna", state: "Andhra Pradesh" },
  { market: "Kavali", commodity: "Groundnut", min_price: 6000, max_price: 6600, modal_price: 6300, district: "Nellore", state: "Andhra Pradesh" },
  { market: "Kavali", commodity: "Rice", min_price: 2050, max_price: 2350, modal_price: 2200, district: "Nellore", state: "Andhra Pradesh" },
  { market: "Kavali", commodity: "Tomato", min_price: 850, max_price: 1050, modal_price: 950, district: "Nellore", state: "Andhra Pradesh" }
];

let latestWeatherState = null;
let latestDiseaseRiskState = null;

function _renderProfileCompletenessBanner(missingFields) {
  const dashBanner = document.getElementById("completeProfileBanner");
  const dashText = document.getElementById("completeProfileMissingText");
  const advBanner = document.getElementById("advisorCompleteProfileBanner");
  const advText = document.getElementById("advisorMissingFieldsText");
  const hasMissing = Array.isArray(missingFields) && missingFields.length > 0;
  const labelStr = hasMissing ? missingFields.join(", ") : "";
  if (dashBanner && dashText) {
    dashBanner.style.display = hasMissing ? "block" : "none";
    dashText.textContent = hasMissing ? `Missing: ${labelStr}` : "";
  }
  if (advBanner && advText) {
    advBanner.style.display = hasMissing ? "block" : "none";
    advText.textContent = hasMissing ? `Missing: ${labelStr}` : "";
  }
}

async function loadAuthoritativeFarmerContext({ forceRefresh = false } = {}) {
  const badge = document.getElementById("advisor-data-status-badge");
  const retryBtn = document.getElementById("retryAdvisorEnvBtn");
  const usedLoc = document.getElementById("used-location");
  const usedSoil = document.getElementById("used-soil");
  const usedPh = document.getElementById("used-ph");
  const usedWater = document.getElementById("used-water");
  const usedSeason = document.getElementById("used-season");
  const usedRain = document.getElementById("used-rainfall");
  const usedTemp = document.getElementById("used-temp");
  const usedMandi = document.getElementById("used-mandi");
  const usedUpdated = document.getElementById("used-last-updated");

  if (badge) {
    badge.textContent = "⚪ Loading context...";
    badge.style.background = "#f1f5f9";
    badge.style.color = "#475569";
  }
  if (retryBtn) retryBtn.style.display = "none";

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 8000);

  try {
    const endpoint = farmerSessionToken ? "/api/me/context" : "/api/env/context";
    const qs = forceRefresh ? "?refresh=1" : "";
    let res = await fetch(`${BACKEND_URL}${endpoint}${qs}`, {
      headers: getFarmerAuthHeaders(),
      signal: controller.signal
    });

    // Recover gracefully if server restarted or Vercel /tmp SQLite cold-started (stale token -> 401)
    if (res.status === 401) {
      farmerSessionToken = "";
      localStorage.removeItem("krushakseva_farmer_token");
      if (registeredFarmer && registeredFarmer.phone) {
        let loginRes = await fetch(`${BACKEND_URL}/api/auth/login-no-otp`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ phone: registeredFarmer.phone }),
          signal: controller.signal
        });
        if (loginRes.status === 404) {
          await fetch(`${BACKEND_URL}/api/farmer-profile`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(registeredFarmer),
            signal: controller.signal
          });
          loginRes = await fetch(`${BACKEND_URL}/api/auth/login-no-otp`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone: registeredFarmer.phone }),
            signal: controller.signal
          });
        }
        if (loginRes.ok) {
          const authData = await loginRes.json();
          if (authData && authData.farmer_token) {
            farmerSessionToken = authData.farmer_token;
            localStorage.setItem("krushakseva_farmer_token", farmerSessionToken);
            res = await fetch(`${BACKEND_URL}/api/me/context${qs}`, {
              headers: getFarmerAuthHeaders(),
              signal: controller.signal
            });
          }
        }
      }
      if (!res.ok) {
        res = await fetch(`${BACKEND_URL}/api/env/context${qs}`, {
          signal: controller.signal
        });
      }
    }

    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const ctx = await res.json();
    if (ctx.phone) {
      const mergedProfile = {
        ...(registeredFarmer || {}),
        phone: ctx.phone,
        name: ctx.name,
        location: ctx.location,
        district: ctx.district,
        mandal: ctx.mandal,
        latitude: ctx.lat,
        longitude: ctx.lon,
        soil_type: ctx.soil?.type || "",
        soil_ph: ctx.soil?.ph,
        water_availability: ctx.water_source?.availability || "",
        irrigation_method: ctx.water_source?.method || "",
        season: ctx.season || "",
        land_size_acres: ctx.acreage,
        crop_type: ctx.crop_type || "",
        preferred_language: ctx.language || "en"
      };
      saveLocalProfile(mergedProfile);
    }

    const missing = Array.isArray(ctx.missing_fields) ? ctx.missing_fields : [];
    _renderProfileCompletenessBanner(missing);

    const env = ctx.environmental || {};
    if (env.temp_c != null || env.rainfall_7d_mm != null) {
      latestWeatherState = {
        temp: env.temp_c,
        humidity: env.humidity_pct,
        rainfall: env.rainfall_7d_mm,
        condition: env.condition,
        status: env.cached ? "cached" : "live"
      };
    }

    if (usedLoc) usedLoc.textContent = ctx.location || "Not provided";
    if (usedSoil) usedSoil.textContent = ctx.soil?.type || "Not provided";
    if (usedPh) usedPh.textContent = ctx.soil?.ph != null ? String(ctx.soil.ph) : "Not provided";
    if (usedWater) {
      const avail = ctx.water_source?.availability;
      const meth = ctx.water_source?.method;
      usedWater.textContent = avail ? (meth ? `${avail} (${meth})` : avail) : "Not provided";
    }
    if (usedSeason) usedSeason.textContent = ctx.season || "Not provided";
    if (usedRain) usedRain.textContent = env.rainfall_7d_mm != null ? `${env.rainfall_7d_mm} mm` : "Unavailable";
    if (usedTemp) usedTemp.textContent = env.temp_c != null ? `${env.temp_c}°C` : "Unavailable";
    if (usedMandi) {
      usedMandi.textContent = activeMandiData && !activeMandiData.isDemo
        ? "AGMARKNET (Live)"
        : "Not loaded / Unavailable";
    }

    const formattedTime = env.last_updated ? new Date(env.last_updated).toLocaleString() : "-";
    if (usedUpdated) usedUpdated.textContent = env.cached ? `${formattedTime} (cached)` : formattedTime;

    if (badge) {
      if (env.state === "loaded") {
        badge.textContent = `🟢 Loaded (${formattedTime})`;
        badge.style.background = "#dcfce7";
        badge.style.color = "#166534";
      } else if (env.state === "cached") {
        badge.textContent = `🟡 Loaded (cached — ${formattedTime})`;
        badge.style.background = "#fef3c7";
        badge.style.color = "#92400e";
      } else if (env.state === "missing_profile_data") {
        badge.textContent = "🟠 Missing profile data";
        badge.style.background = "#ffedd5";
        badge.style.color = "#9a3412";
      } else {
        badge.textContent = `🔴 Failed: ${env.error_reason || "Weather unavailable"}`;
        badge.style.background = "#fee2e2";
        badge.style.color = "#991b1b";
        if (retryBtn) retryBtn.style.display = "inline-block";
      }
    }
  } catch (err) {
    const reason = err.name === "AbortError" ? "Request timed out (8s)" : (err.message || "Network error");
    if (badge) {
      badge.textContent = `🔴 Failed: ${reason}`;
      badge.style.background = "#fee2e2";
      badge.style.color = "#991b1b";
    }
    if (retryBtn) retryBtn.style.display = "inline-block";
    if (usedUpdated) usedUpdated.textContent = "-";
  } finally {
    clearTimeout(timeoutId);
  }
}

const CROP_KNOWLEDGE_BASE = {
  Rice: {
    soil: ["alluvial", "clayey", "loamy"],
    phMin: 5.5,
    phMax: 7.0,
    tempMin: 20,
    tempMax: 35,
    rainMin: 1000,
    rainMax: 2000,
    waterRequirement: "High",
    seasons: ["Kharif", "Rabi"],
    durationDays: 120,
    typicalYieldMin: 18,
    typicalYieldMax: 25,
    cultivationCostPerAcre: 18000,
    diseaseRisk: "Blast, BLB",
    marketDemand: "High",
    icon: "🌾"
  },
  Groundnut: {
    soil: ["sandy", "loamy", "alluvial"],
    phMin: 6.0,
    phMax: 7.5,
    tempMin: 20,
    tempMax: 30,
    rainMin: 500,
    rainMax: 1000,
    waterRequirement: "Low",
    seasons: ["Kharif", "Rabi"],
    durationDays: 110,
    typicalYieldMin: 8,
    typicalYieldMax: 12,
    cultivationCostPerAcre: 15000,
    diseaseRisk: "Tikka Leaf Spot",
    marketDemand: "Medium",
    icon: "🥜"
  },
  Maize: {
    soil: ["alluvial", "loamy", "red"],
    phMin: 5.8,
    phMax: 7.2,
    tempMin: 18,
    tempMax: 27,
    rainMin: 600,
    rainMax: 1200,
    waterRequirement: "Medium",
    seasons: ["Kharif", "Rabi"],
    durationDays: 100,
    typicalYieldMin: 15,
    typicalYieldMax: 22,
    cultivationCostPerAcre: 12000,
    diseaseRisk: "Turcicum Blight",
    marketDemand: "High",
    icon: "🌽"
  },
  Cotton: {
    soil: ["black", "alluvial"],
    phMin: 6.0,
    phMax: 8.0,
    tempMin: 21,
    tempMax: 30,
    rainMin: 500,
    rainMax: 1100,
    waterRequirement: "Medium",
    seasons: ["Kharif"],
    durationDays: 160,
    typicalYieldMin: 10,
    typicalYieldMax: 15,
    cultivationCostPerAcre: 20000,
    diseaseRisk: "Bollworm",
    marketDemand: "High",
    icon: "🧶"
  },
  Tomato: {
    soil: ["sandy", "loamy", "red", "alluvial"],
    phMin: 6.0,
    phMax: 7.0,
    tempMin: 18,
    tempMax: 32,
    rainMin: 400,
    rainMax: 800,
    waterRequirement: "Medium",
    seasons: ["Kharif", "Rabi"],
    durationDays: 90,
    typicalYieldMin: 80,
    typicalYieldMax: 120,
    cultivationCostPerAcre: 25000,
    diseaseRisk: "Early Blight",
    marketDemand: "High",
    icon: "🍅"
  },
  Wheat: {
    soil: ["clayey", "loamy", "alluvial"],
    phMin: 6.0,
    phMax: 7.5,
    tempMin: 10,
    tempMax: 25,
    rainMin: 400,
    rainMax: 750,
    waterRequirement: "Medium",
    seasons: ["Rabi"],
    durationDays: 130,
    typicalYieldMin: 16,
    typicalYieldMax: 22,
    cultivationCostPerAcre: 14000,
    diseaseRisk: "Rust, Mildew",
    marketDemand: "High",
    icon: "🌾"
  },
  Chilli: {
    soil: ["loamy", "black", "red", "alluvial"],
    phMin: 6.0,
    phMax: 7.5,
    tempMin: 20,
    tempMax: 35,
    rainMin: 600,
    rainMax: 1000,
    waterRequirement: "Medium",
    seasons: ["Kharif", "Rabi"],
    durationDays: 140,
    typicalYieldMin: 12,
    typicalYieldMax: 18,
    cultivationCostPerAcre: 22000,
    diseaseRisk: "Anthracnose",
    marketDemand: "High",
    icon: "🌶"
  },
  Chickpea: {
    soil: ["clayey", "loamy", "black"],
    phMin: 6.0,
    phMax: 7.2,
    tempMin: 15,
    tempMax: 25,
    rainMin: 350,
    rainMax: 500,
    waterRequirement: "Low",
    seasons: ["Rabi"],
    durationDays: 110,
    typicalYieldMin: 6,
    typicalYieldMax: 10,
    cultivationCostPerAcre: 10000,
    diseaseRisk: "Fusarium Wilt",
    marketDemand: "Medium",
    icon: "🌱"
  },
  Mustard: {
    soil: ["loamy", "clayey", "sandy"],
    phMin: 6.0,
    phMax: 7.5,
    tempMin: 10,
    tempMax: 25,
    rainMin: 300,
    rainMax: 500,
    waterRequirement: "Low",
    seasons: ["Rabi"],
    durationDays: 110,
    typicalYieldMin: 5,
    typicalYieldMax: 8,
    cultivationCostPerAcre: 8000,
    diseaseRisk: "White Rust",
    marketDemand: "Medium",
    icon: "🌼"
  },
  Potato: {
    soil: ["sandy", "loamy", "alluvial"],
    phMin: 5.2,
    phMax: 6.5,
    tempMin: 15,
    tempMax: 22,
    rainMin: 500,
    rainMax: 800,
    waterRequirement: "Medium",
    seasons: ["Rabi"],
    durationDays: 100,
    typicalYieldMin: 80,
    typicalYieldMax: 120,
    cultivationCostPerAcre: 28000,
    diseaseRisk: "Late Blight",
    marketDemand: "High",
    icon: "🥔"
  },
  Grape: {
    soil: ["loamy", "sandy", "red", "alluvial", "black"],
    phMin: 6.0,
    phMax: 7.5,
    tempMin: 15,
    tempMax: 35,
    rainMin: 500,
    rainMax: 900,
    waterRequirement: "Medium",
    seasons: ["Kharif", "Rabi"],
    durationDays: 150,
    typicalYieldMin: 40,
    typicalYieldMax: 70,
    cultivationCostPerAcre: 45000,
    diseaseRisk: "Downy Mildew, Black Rot, Esca",
    marketDemand: "High",
    icon: "🍇"
  },
  Apple: {
    soil: ["loamy", "alluvial"],
    phMin: 5.5,
    phMax: 6.8,
    tempMin: 5,
    tempMax: 24,
    rainMin: 700,
    rainMax: 1200,
    waterRequirement: "Medium",
    seasons: ["Rabi"],
    durationDays: 180,
    typicalYieldMin: 30,
    typicalYieldMax: 50,
    cultivationCostPerAcre: 40000,
    diseaseRisk: "Apple Scab, Cedar Rust",
    marketDemand: "High",
    icon: "🍎"
  }
};

const CROP_SEASONAL_DATA = {
  Rice: {
    Kharif: {
      typicalYieldMin: 20,
      typicalYieldMax: 26,
      seedCost: 1500,
      fertilizerCost: 3500,
      pesticideCost: 2000,
      labourCost: 6000,
      irrigationCost: 1000,
      machineryCost: 3000,
      otherCosts: 1000,
      waterRequirement: "High",
      durationDays: 120,
      rainMin: 1000,
      rainMax: 2000,
      tempMin: 22,
      tempMax: 35
    },
    Rabi: {
      typicalYieldMin: 18,
      typicalYieldMax: 24,
      seedCost: 1500,
      fertilizerCost: 3500,
      pesticideCost: 2200,
      labourCost: 6500,
      irrigationCost: 3000,
      machineryCost: 3000,
      otherCosts: 1200,
      waterRequirement: "High",
      durationDays: 130,
      rainMin: 400,
      rainMax: 800,
      tempMin: 18,
      tempMax: 30
    },
    Zaid: {
      typicalYieldMin: 14,
      typicalYieldMax: 18,
      seedCost: 1500,
      fertilizerCost: 3000,
      pesticideCost: 1800,
      labourCost: 5500,
      irrigationCost: 4500,
      machineryCost: 2500,
      otherCosts: 1000,
      waterRequirement: "High",
      durationDays: 100,
      rainMin: 100,
      rainMax: 400,
      tempMin: 25,
      tempMax: 40
    }
  },
  Groundnut: {
    Kharif: {
      typicalYieldMin: 8,
      typicalYieldMax: 12,
      seedCost: 3000,
      fertilizerCost: 2500,
      pesticideCost: 1500,
      labourCost: 4500,
      irrigationCost: 500,
      machineryCost: 2500,
      otherCosts: 800,
      waterRequirement: "Low",
      durationDays: 110,
      rainMin: 500,
      rainMax: 1000,
      tempMin: 22,
      tempMax: 32
    },
    Rabi: {
      typicalYieldMin: 9,
      typicalYieldMax: 13,
      seedCost: 3200,
      fertilizerCost: 2800,
      pesticideCost: 1600,
      labourCost: 5000,
      irrigationCost: 2000,
      machineryCost: 2500,
      otherCosts: 900,
      waterRequirement: "Low",
      durationDays: 115,
      rainMin: 200,
      rainMax: 500,
      tempMin: 18,
      tempMax: 28
    },
    Zaid: {
      typicalYieldMin: 7,
      typicalYieldMax: 10,
      seedCost: 3000,
      fertilizerCost: 2200,
      pesticideCost: 1400,
      labourCost: 4000,
      irrigationCost: 3000,
      machineryCost: 2000,
      otherCosts: 800,
      waterRequirement: "Low",
      durationDays: 95,
      rainMin: 50,
      rainMax: 300,
      tempMin: 24,
      tempMax: 38
    }
  },
  Maize: {
    Kharif: {
      typicalYieldMin: 16,
      typicalYieldMax: 22,
      seedCost: 2000,
      fertilizerCost: 3000,
      pesticideCost: 1800,
      labourCost: 4500,
      irrigationCost: 800,
      machineryCost: 2500,
      otherCosts: 900,
      waterRequirement: "Medium",
      durationDays: 100,
      rainMin: 600,
      rainMax: 1200,
      tempMin: 20,
      tempMax: 32
    },
    Rabi: {
      typicalYieldMin: 18,
      typicalYieldMax: 25,
      seedCost: 2200,
      fertilizerCost: 3200,
      pesticideCost: 2000,
      labourCost: 5000,
      irrigationCost: 2200,
      machineryCost: 2500,
      otherCosts: 1000,
      waterRequirement: "Medium",
      durationDays: 115,
      rainMin: 200,
      rainMax: 600,
      tempMin: 15,
      tempMax: 28
    },
    Zaid: {
      typicalYieldMin: 12,
      typicalYieldMax: 16,
      seedCost: 2000,
      fertilizerCost: 2500,
      pesticideCost: 1500,
      labourCost: 3800,
      irrigationCost: 3200,
      machineryCost: 2000,
      otherCosts: 800,
      waterRequirement: "Medium",
      durationDays: 90,
      rainMin: 100,
      rainMax: 400,
      tempMin: 22,
      tempMax: 38
    }
  },
  Cotton: {
    Kharif: {
      typicalYieldMin: 8,
      typicalYieldMax: 14,
      seedCost: 4000,
      fertilizerCost: 4000,
      pesticideCost: 3500,
      labourCost: 6500,
      irrigationCost: 1500,
      machineryCost: 3000,
      otherCosts: 1500,
      waterRequirement: "Medium",
      durationDays: 160,
      rainMin: 600,
      rainMax: 1200,
      tempMin: 22,
      tempMax: 35
    },
    Rabi: null,
    Zaid: null
  },
  Tomato: {
    Kharif: {
      typicalYieldMin: 70,
      typicalYieldMax: 100,
      seedCost: 5000,
      fertilizerCost: 5000,
      pesticideCost: 4000,
      labourCost: 7000,
      irrigationCost: 1500,
      machineryCost: 2500,
      otherCosts: 1500,
      waterRequirement: "Medium",
      durationDays: 90,
      rainMin: 500,
      rainMax: 900,
      tempMin: 20,
      tempMax: 32
    },
    Rabi: {
      typicalYieldMin: 80,
      typicalYieldMax: 120,
      seedCost: 5500,
      fertilizerCost: 5500,
      pesticideCost: 4200,
      labourCost: 7500,
      irrigationCost: 2500,
      machineryCost: 2500,
      otherCosts: 1800,
      waterRequirement: "Medium",
      durationDays: 100,
      rainMin: 200,
      rainMax: 500,
      tempMin: 16,
      tempMax: 28
    },
    Zaid: {
      typicalYieldMin: 50,
      typicalYieldMax: 80,
      seedCost: 5000,
      fertilizerCost: 4500,
      pesticideCost: 3500,
      labourCost: 6000,
      irrigationCost: 4000,
      machineryCost: 2000,
      otherCosts: 1200,
      waterRequirement: "Medium",
      durationDays: 85,
      rainMin: 50,
      rainMax: 300,
      tempMin: 24,
      tempMax: 38
    }
  },
  Wheat: {
    Kharif: null,
    Rabi: {
      typicalYieldMin: 16,
      typicalYieldMax: 22,
      seedCost: 2200,
      fertilizerCost: 3200,
      pesticideCost: 1500,
      labourCost: 4500,
      irrigationCost: 2000,
      machineryCost: 2800,
      otherCosts: 1000,
      waterRequirement: "Medium",
      durationDays: 120,
      rainMin: 400,
      rainMax: 700,
      tempMin: 12,
      tempMax: 25
    },
    Zaid: null
  },
  Chilli: {
    Kharif: {
      typicalYieldMin: 12,
      typicalYieldMax: 16,
      seedCost: 6000,
      fertilizerCost: 6000,
      pesticideCost: 5000,
      labourCost: 8000,
      irrigationCost: 2000,
      machineryCost: 3000,
      otherCosts: 2000,
      waterRequirement: "Medium",
      durationDays: 140,
      rainMin: 600,
      rainMax: 1100,
      tempMin: 20,
      tempMax: 35
    },
    Rabi: {
      typicalYieldMin: 14,
      typicalYieldMax: 18,
      seedCost: 6500,
      fertilizerCost: 6500,
      pesticideCost: 5200,
      labourCost: 8500,
      irrigationCost: 3500,
      machineryCost: 3000,
      otherCosts: 2200,
      waterRequirement: "Medium",
      durationDays: 150,
      rainMin: 300,
      rainMax: 700,
      tempMin: 18,
      tempMax: 30
    },
    Zaid: null
  },
  Chickpea: {
    Kharif: null,
    Rabi: {
      typicalYieldMin: 6,
      typicalYieldMax: 10,
      seedCost: 2000,
      fertilizerCost: 2000,
      pesticideCost: 1200,
      labourCost: 3500,
      irrigationCost: 1000,
      machineryCost: 2000,
      otherCosts: 800,
      waterRequirement: "Low",
      durationDays: 110,
      rainMin: 350,
      rainMax: 500,
      tempMin: 15,
      tempMax: 25
    },
    Zaid: null
  },
  Mustard: {
    Kharif: null,
    Rabi: {
      typicalYieldMin: 5,
      typicalYieldMax: 8,
      seedCost: 1000,
      fertilizerCost: 2200,
      pesticideCost: 1200,
      labourCost: 3000,
      irrigationCost: 1000,
      machineryCost: 1800,
      otherCosts: 800,
      waterRequirement: "Low",
      durationDays: 110,
      rainMin: 300,
      rainMax: 500,
      tempMin: 10,
      tempMax: 25
    },
    Zaid: null
  },
  Potato: {
    Kharif: null,
    Rabi: {
      typicalYieldMin: 80,
      typicalYieldMax: 120,
      seedCost: 8000,
      fertilizerCost: 6000,
      pesticideCost: 3000,
      labourCost: 7000,
      irrigationCost: 3000,
      machineryCost: 2500,
      otherCosts: 1500,
      waterRequirement: "Medium",
      durationDays: 100,
      rainMin: 500,
      rainMax: 800,
      tempMin: 15,
      tempMax: 22
    },
    Zaid: null
  }
};

const CropEngine = {
  calculateSuitability(cropName, profile, weather) {
    const crop = CROP_KNOWLEDGE_BASE[cropName];
    if (!crop) return null;

    const activeSeason = document.getElementById("calc-season")?.value || "kharif";
    const activeSeasonNorm = activeSeason.charAt(0).toUpperCase() + activeSeason.slice(1).toLowerCase();
    const seasonal = CROP_SEASONAL_DATA[cropName]?.[activeSeasonNorm];
    if (!seasonal) {
      seasonScore = crop.seasons?.some(s => s.toLowerCase() === activeSeason.toLowerCase()) ? 85 : 50;
      const tempVal = Number.isFinite(parseFloat(weather?.temp)) ? parseFloat(weather.temp) : null;
      if (tempVal !== null && tempVal >= crop.tempMin && tempVal <= crop.tempMax) tempScore = 90;
      else if (tempVal !== null) tempScore = Math.max(40, Math.round(90 - Math.abs(tempVal - (crop.tempMin + crop.tempMax) / 2) * 5));
      else tempScore = 65;
      rainScore = 70;
    }

    // Soil compatibility
    const cropSoil = crop.soil;
    const farmerSoil = (profile.soil_type || "loamy").toLowerCase();
    let soilScore = 30;
    if (cropSoil.includes(farmerSoil)) {
      soilScore = 100;
    } else if (farmerSoil === "loamy" || farmerSoil === "alluvial") {
      soilScore = 70;
    }

    // pH compatibility
    const farmerPh = parseFloat(profile.soil_ph) || 6.5;
    let phScore = 100;
    if (farmerPh < crop.phMin) {
      const diff = crop.phMin - farmerPh;
      phScore = Math.max(40, Math.round(100 - diff * 40));
    } else if (farmerPh > crop.phMax) {
      const diff = farmerPh - crop.phMax;
      phScore = Math.max(40, Math.round(100 - diff * 40));
    }

    // Temperature & Rainfall suitability (derived from seasonal profile if suitable)
    let tempScore = 10;
    let rainScore = 10;
    let seasonScore = 10;
    let waterScore = 50;

    if (seasonal) {
      seasonScore = 100;
      
      const temp = weather?.temp || 28;
      if (temp >= seasonal.tempMin && temp <= seasonal.tempMax) {
        tempScore = 100;
      } else {
        const mid = (seasonal.tempMin + seasonal.tempMax) / 2;
        const diff = Math.abs(temp - mid);
        tempScore = Math.max(40, Math.round(100 - diff * 8));
      }

      const rain = Number.isFinite(parseFloat(weather?.rainfall)) ? parseFloat(weather.rainfall) : null;
      if (rain === null) {
        rainScore = 65;
      } else if (rain >= 5 && rain <= 45) {
        rainScore = 90;
      } else if (rain > 80) {
        rainScore = 60;
      } else if (rain < 2 && (profile.water_availability || "").toLowerCase() === "low") {
        rainScore = 50;
      } else {
        rainScore = 78;
      }

      // Water suitability matching water requirement of this season
      const waterAvail = (profile.water_availability || "Medium").toLowerCase();
      if (seasonal.waterRequirement === "High") {
        if (waterAvail === "high") waterScore = 100;
        else if (waterAvail === "medium") waterScore = 60;
        else waterScore = 20;
      } else if (seasonal.waterRequirement === "Medium") {
        if (waterAvail === "high") waterScore = 90;
        else if (waterAvail === "medium") waterScore = 100;
        else waterScore = 50;
      } else {
        if (waterAvail === "high") waterScore = 70;
        else if (waterAvail === "medium") waterScore = 90;
        else waterScore = 100;
      }
    }

    // Market score
    let marketScore = 80;
    if (crop.marketDemand === "High") marketScore = 100;
    else if (crop.marketDemand === "Medium") marketScore = 80;
    else marketScore = 60;

    // Risk score
    let riskScore = 90;
    try {
      const history = JSON.parse(localStorage.getItem("krushakseva_diagnosis_history") || "[]");
      const cropIncidents = history.filter(h => h.crop.toLowerCase().includes(cropName.toLowerCase()));
      if (cropIncidents.length > 0) {
        riskScore = Math.max(40, 90 - cropIncidents.length * 15);
      }
    } catch (e) {}

    const overallSuitability = Math.round(
      (soilScore * 0.2) +
      (phScore * 0.1) +
      (tempScore * 0.15) +
      (rainScore * 0.15) +
      (waterScore * 0.2) +
      (seasonScore * 0.2)
    );

    return {
      overallSuitability,
      soilScore,
      phScore,
      tempScore,
      rainScore,
      waterScore,
      seasonScore,
      marketScore,
      riskScore
    };
  },

  estimateYieldRange(cropName, suitabilityScore, landSize) {
    const crop = CROP_KNOWLEDGE_BASE[cropName];
    const activeSeason = document.getElementById("calc-season")?.value || "kharif";
    const activeSeasonNorm = activeSeason.charAt(0).toUpperCase() + activeSeason.slice(1).toLowerCase();
    const seasonal = CROP_SEASONAL_DATA[cropName]?.[activeSeasonNorm];

    let baseMin = crop.typicalYieldMin;
    let baseMax = crop.typicalYieldMax;
    let seasonalPenalty = 1.0;

    if (seasonal) {
      baseMin = seasonal.typicalYieldMin;
      baseMax = seasonal.typicalYieldMax;
    } else {
      seasonalPenalty = 0.2; // off-season penalty
    }

    const suitabilityFactor = 0.5 + (suitabilityScore / 100) * 0.5;
    const yieldPerAcreMin = parseFloat((baseMin * suitabilityFactor * seasonalPenalty).toFixed(1));
    const yieldPerAcreMax = parseFloat((baseMax * suitabilityFactor * seasonalPenalty).toFixed(1));
    
    return {
      yieldPerAcreMin,
      yieldPerAcreMax,
      expectedYieldMin: parseFloat((yieldPerAcreMin * landSize).toFixed(1)),
      expectedYieldMax: parseFloat((yieldPerAcreMax * landSize).toFixed(1))
    };
  },

  calculateFinancials(cropName, yieldRange, landSize, mandiPrice) {
    const crop = CROP_KNOWLEDGE_BASE[cropName];
    const activeSeason = document.getElementById("calc-season")?.value || "kharif";
    const activeSeasonNorm = activeSeason.charAt(0).toUpperCase() + activeSeason.slice(1).toLowerCase();
    const seasonal = CROP_SEASONAL_DATA[cropName]?.[activeSeasonNorm];

    let costPerAcre = crop.cultivationCostPerAcre;
    if (seasonal) {
      costPerAcre = seasonal.seedCost + seasonal.fertilizerCost + seasonal.pesticideCost +
                    seasonal.labourCost + seasonal.irrigationCost + seasonal.machineryCost +
                    seasonal.otherCosts;
    }

    const totalCost = Math.round(costPerAcre * landSize);
    
    const revenueMin = Math.round(yieldRange.expectedYieldMin * mandiPrice);
    const revenueMax = Math.round(yieldRange.expectedYieldMax * mandiPrice);
    
    const profitMin = revenueMin - totalCost;
    const profitMax = revenueMax - totalCost;
    
    const profitMarginMin = revenueMin > 0 ? parseFloat(((profitMin / revenueMin) * 100).toFixed(1)) : 0;
    const profitMarginMax = revenueMax > 0 ? parseFloat(((profitMax / revenueMax) * 100).toFixed(1)) : 0;
    
    // Deterministic ranges (+/-10% yield variance, +/-5% price variance, +/-5% cost variance)
    const lowRev = Math.round((yieldRange.expectedYieldMin * 0.9) * (mandiPrice * 0.95));
    const highRev = Math.round((yieldRange.expectedYieldMax * 1.1) * (mandiPrice * 1.1));
    const lowCost = Math.round(totalCost * 0.95);
    const highCost = Math.round(totalCost * 1.05);

    const profitRangeMin = Math.round(lowRev - highCost);
    const profitRangeMax = Math.round(highRev - lowCost);

    return {
      costPerAcre,
      totalCost,
      revenueMin,
      revenueMax,
      profitMin,
      profitMax,
      profitMarginMin,
      profitMarginMax,
      profitRangeMin,
      profitRangeMax
    };
  },

  evaluateCrop(cropName, profile, weather, mandiPrice, landSize) {
    const suitability = this.calculateSuitability(cropName, profile, weather);
    const yieldRange = this.estimateYieldRange(cropName, suitability.overallSuitability, landSize);
    const financials = this.calculateFinancials(cropName, yieldRange, landSize, mandiPrice);
    
    let confidence = "High";
    if (weather.status === "unavailable" || activeMandiData?.isDemo) {
      confidence = "Medium";
    }
    if (weather.status === "unavailable" && activeMandiData?.isDemo) {
      confidence = "Low";
    }

    return {
      crop: cropName,
      suitability: suitability.overallSuitability,
      scores: suitability,
      yieldRange,
      financials,
      confidence,
      mandiPrice,
      diseaseRisk: CROP_KNOWLEDGE_BASE[cropName].diseaseRisk,
      marketDemand: CROP_KNOWLEDGE_BASE[cropName].marketDemand,
      icon: CROP_KNOWLEDGE_BASE[cropName].icon
    };
  }
};

const CropRecommendation = {
  findBestRecommendations(evaluationList) {
    if (!evaluationList || evaluationList.length === 0) return null;
    
    let bestOverall = evaluationList[0];
    evaluationList.forEach(e => {
      if (e.suitability > bestOverall.suitability) bestOverall = e;
    });

    let highestProfit = evaluationList[0];
    evaluationList.forEach(e => {
      if (e.financials.profitMax > highestProfit.financials.profitMax) highestProfit = e;
    });

    let bestSoil = evaluationList[0];
    evaluationList.forEach(e => {
      if (e.scores.soilScore > bestSoil.scores.soilScore) bestSoil = e;
    });

    let lowestWater = evaluationList[0];
    const waterMapping = { "Low": 1, "Medium": 2, "High": 3 };
    evaluationList.forEach(e => {
      const eReq = CROP_KNOWLEDGE_BASE[e.crop].waterRequirement;
      const lwReq = CROP_KNOWLEDGE_BASE[lowestWater.crop].waterRequirement;
      if (waterMapping[eReq] < waterMapping[lwReq]) lowestWater = e;
    });

    let lowestRisk = evaluationList[0];
    evaluationList.forEach(e => {
      if (e.scores.riskScore > lowestRisk.scores.riskScore) lowestRisk = e;
    });

    return {
      bestOverall,
      highestProfit,
      bestSoil,
      lowestWater,
      lowestRisk
    };
  }
};

function generateAIAdvisoryExplanation(evalItem) {
  const crop = evalItem.crop;
  const isTe = currentLang === "te";
  
  let explanation = "";
  if (isTe) {
    explanation += `<h3 style="font-weight:700; color:var(--text-main); margin-bottom:8px;">${translateMandiTerm(crop)} ఎందుకు ఉత్తమ ఎంపిక?</h3><ul style="margin-top:8px; display:flex; flex-direction:column; gap:6px; padding-left:20px; list-style-type:disc; color:var(--text-main);">`;
    explanation += `<li><strong>నేల అనుకూలత:</strong> మీ క్షేత్ర నేల రకానికి ఈ పంట ${evalItem.scores.soilScore}% అనుకూలంగా ఉంది.</li>`;
    explanation += `<li><strong>వాతావరణం:</strong> ప్రస్తుత ఉష్ణోగ్రత మరియు వర్షపాతం ఈ పంట అవసరాలకు ${evalItem.scores.tempScore}% సరిపోతాయి.</li>`;
    explanation += `<li><strong>మార్కెట్ విలువ:</strong> మండి మార్కెట్లో క్వింటాలుకు ₹${evalItem.mandiPrice.toLocaleString()} సగటు ధర లభిస్తుంది.</li>`;
    explanation += `<li><strong>లాభాల అంచనా:</strong> ఈ పంట సాగు ద్వారా హెక్టారుకు ₹${evalItem.financials.profitMin.toLocaleString()} నుండి ₹${evalItem.financials.profitMax.toLocaleString()} నికర లాభం పొందవచ్చు.</li>`;
    explanation += `</ul>`;
  } else {
    explanation += `<h3 style="font-weight:700; color:var(--text-main); margin-bottom:8px;">Why ${crop} is the Best Match?</h3><ul style="margin-top:8px; display:flex; flex-direction:column; gap:6px; padding-left:20px; list-style-type:disc; color:var(--text-main);">`;
    
    if (evalItem.scores.soilScore >= 80) {
      explanation += `<li><strong>Soil Compatibility:</strong> Highly compatible with your registered soil type (Compatibility Score: ${evalItem.scores.soilScore}%).</li>`;
    } else {
      explanation += `<li><strong>Soil Compatibility:</strong> Sub-optimal soil fit (Compatibility Score: ${evalItem.scores.soilScore}%) but manageable with local soil additives.</li>`;
    }
    
    if (evalItem.scores.tempScore >= 80) {
      explanation += `<li><strong>Climate Suitability:</strong> Temperature conditions are perfect for growth (Climate Match: ${evalItem.scores.tempScore}%).</li>`;
    } else {
      explanation += `<li><strong>Climate Suitability:</strong> Temperatures are slightly extreme but within acceptable cultivation limits.</li>`;
    }
    
    explanation += `<li><strong>Profit Outlook:</strong> Strong financial prospects with expected profit margins between ${evalItem.financials.profitMarginMin}% and ${evalItem.financials.profitMarginMax}%.</li>`;
    explanation += `<li><strong>Water/Irrigation match:</strong> Suitable water allocation profile aligned with your available irrigation sources.</li>`;
    
    if (evalItem.scores.riskScore < 70) {
      explanation += `<li>⚠️ <strong>Risk Warning:</strong> Moderate local disease history noted for ${crop} (Blast/Blight risk). Keep crop doctor monitoring enabled.</li>`;
    } else {
      explanation += `<li>✓ <strong>Low Disease Risk:</strong> Crop shows low historical disease occurrences in this geographical sector.</li>`;
    }
    
    explanation += `</ul>`;
  }
  
  return explanation;
}

function getMandiPriceForCrop(crop) {
  if (!crop) return 2000;
  
  // 1. Try to get cached official mandi price
  try {
    const cacheKey = `krushakseva_mandi_cache_${crop.toLowerCase().replace(/\s+/g, "_")}`;
    const cached = JSON.parse(localStorage.getItem(cacheKey) || "null");
    if (cached && cached.data && cached.data.nearest_markets && cached.data.nearest_markets.length) {
      const prices = cached.data.nearest_markets.map(m => Number(m.price ?? m.modal_price)).filter(Number.isFinite);
      if (prices.length) {
        return Math.round(prices.reduce((a, b) => a + b, 0) / prices.length);
      }
    }
  } catch (err) {
    console.log("Could not read mandi price from cache:", err);
  }

  // 2. Try to get demo market price for the selected market
  try {
    const marketSelect = document.getElementById("filter-mandi-market");
    const activeMarket = marketSelect ? marketSelect.value : "Nellore";
    const res = getDemoMarketPrice(crop, activeMarket);
    if (res && typeof res === "object" && res.modal) {
      return res.modal;
    }
    if (typeof res === "number") {
      return res;
    }
  } catch (e) {}

  // 3. Fallback to base reference crop price
  return getDemoBasePriceForCrop(crop);
}

function syncAdvisorInputsFromProfile(profile) {
  if (!profile) return;
  const acresInput = document.getElementById("calc-acres");
  const seasonSelect = document.getElementById("calc-season");
  if (acresInput && profile.land_size_acres !== null && profile.land_size_acres !== undefined && profile.land_size_acres !== "") {
    acresInput.value = profile.land_size_acres;
  }
  if (seasonSelect && profile.season) {
    const sLow = String(profile.season).trim().toLowerCase();
    const matchedOpt = Array.from(seasonSelect.options).find(o => o.value.toLowerCase() === sLow);
    if (matchedOpt) seasonSelect.value = matchedOpt.value;
  }
}

// Bind compareCropsBtn click event (documented CSV suitability + economics via /api/advisor/compare)
const compareCropsBtn = document.getElementById("compareCropsBtn");
if (compareCropsBtn) {
  compareCropsBtn.addEventListener("click", async () => {
    const checkedBoxes = document.querySelectorAll("input[name='crop_compare_pref']:checked");
    const selectedCrops = Array.from(checkedBoxes).map(cb => cb.value);

    if (selectedCrops.length < 1) {
      alert(currentLang === "te" ? "దయచేసి కనీసం 1 పంటను ఎంచుకోండి." : "Please select at least 1 crop to compare.");
      return;
    }

    const loading = document.getElementById("compareCropsLoading");
    const resultBox = document.getElementById("advisorComparisonResultBox");
    const tbody = document.getElementById("cropComparisonTableBody");
    const verBanner = document.getElementById("advisorVerificationBanner");
    const excludedBox = document.getElementById("advisorExcludedBox");
    const excludedList = document.getElementById("advisorExcludedList");
    const bannerEl = document.getElementById("bestCropRecommendationBanner");
    const bestNameEl = document.getElementById("bestCropNameText");
    const bestExpEl = document.getElementById("bestCropExplanationText");

    if (loading) loading.style.display = "block";
    if (resultBox) resultBox.style.display = "block";
    if (tbody) tbody.innerHTML = "";
    if (verBanner) verBanner.style.display = "none";
    if (excludedBox) excludedBox.style.display = "none";
    if (excludedList) excludedList.innerHTML = "";

    const isTe = currentLang === "te";
    const activeSeason = document.getElementById("calc-season")?.value || registeredFarmer?.season || "";
    const activeAcres = parseFloat(document.getElementById("calc-acres")?.value) || registeredFarmer?.land_size_acres || null;

    await loadAuthoritativeFarmerContext();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);

    try {
      const res = await fetch(`${BACKEND_URL}/api/advisor/compare`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...getFarmerAuthHeaders()
        },
        body: JSON.stringify({
          selected_crops: selectedCrops,
          location: registeredFarmer?.location || detectedLocationName || "",
          district: registeredFarmer?.district || "",
          soil_type: registeredFarmer?.soil_type || "",
          soil_ph: registeredFarmer?.soil_ph ?? "",
          water_availability: registeredFarmer?.water_availability || "",
          season: activeSeason,
          acres: activeAcres,
          lang: currentLang
        }),
        signal: controller.signal
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Comparison failed");

      if (loading) loading.style.display = "none";

      // Show UNVERIFIED / missing source notice explicitly
      const notices = [];
      if (data.suitability_verification === "UNVERIFIED") {
        notices.push(
          data.unverified_notice ||
          (isTe ? "UNVERIFIED: crop_suitability.csv లోని నియమాలు ఇంకా ధృవీకరించబడలేదు." : "UNVERIFIED: Suitability rules in data/crop_suitability.csv need source verification.")
        );
      }
      if (data.economics_source_missing) {
        notices.push(
          data.economics_notice ||
          (isTe ? "ఆధారం లేని పంటలకు 'no cost data' చూపబడుతోంది." : "Crops without a documented cost/yield source show 'no cost data'.")
        );
      }
      if (verBanner && notices.length) {
        verBanner.textContent = notices.join(" · ");
        verBanner.style.display = "block";
      }

      const recommended = Array.isArray(data.recommended_crops) ? data.recommended_crops : [];
      const excluded = Array.isArray(data.excluded_crops) ? data.excluded_crops : [];

      if (tbody) {
        tbody.innerHTML = "";
        if (recommended.length === 0) {
          tbody.innerHTML = `<tr><td colspan="14" style="text-align:center; padding:16px; color:var(--text-muted);">${isTe ? "మీ ప్రాంతం/సీజన్ కు అనుకూలమైన పంటలు ఏవీ ఎంచుకున్న జాబితాలో లేవు." : "No selected crops match documented zone/season suitability criteria."}</td></tr>`;
        } else {
          recommended.forEach(item => {
            const econ = item.economics || {};
            const tr = document.createElement("tr");
            const cropLabel = `${item.icon || "🌱"} ${isTe ? translateMandiTerm(item.crop) : item.crop}`;
            const badgeHtml = `<span style="display:inline-block; padding:2px 6px; border-radius:4px; font-size:10px; font-weight:700; background:#fef3c7; color:#92400e;">${item.verification_status || "UNVERIFIED"}</span>`;
            const assumText = Array.isArray(econ.assumptions) ? econ.assumptions.join(" ") : "";

            tr.innerHTML = `
              <td><strong>${cropLabel}</strong></td>
              <td style="font-weight:600; color:var(--primary);">${item.suitability_score}%</td>
              <td style="font-size:11px;">${item.reason || "Suitable"}</td>
              <td>${item.water_requirement || "—"}</td>
              <td>${item.zone || "—"}</td>
              <td>${econ.cost_display || "no cost data"}</td>
              <td>${econ.yield_display || "no cost data"}</td>
              <td>${econ.revenue_display || "no cost data"}</td>
              <td class="net-profit-val" style="font-weight:600;">${econ.profit_display || "no cost data"}</td>
              <td>${econ.margin_display || "no cost data"}</td>
              <td>${badgeHtml}</td>
              <td style="font-size:11px;">${econ.source ? `${econ.source} (${econ.year || "n/a"})` : (item.source_note || "UNVERIFIED")}</td>
              <td style="font-size:11px;">${econ.price_display || "Mandi price unavailable"}</td>
              <td style="font-size:11px; max-width:220px;">${assumText}</td>
            `;
            tbody.appendChild(tr);
          });
        }
      }

      if (excludedBox && excludedList && excluded.length > 0) {
        excludedList.innerHTML = "";
        excluded.forEach(ex => {
          const li = document.createElement("li");
          li.innerHTML = `<strong>${isTe ? translateMandiTerm(ex.crop) : ex.crop}</strong> [${ex.verification_status || "UNVERIFIED"}]: ${ex.reason}`;
          excludedList.appendChild(li);
        });
        excludedBox.style.display = "block";
      }

      if (bannerEl) {
        if (data.best_crop) {
          const b = data.best_crop;
          const bTag = b.verification_status ? ` [${b.verification_status}]` : "";
          if (bestNameEl) bestNameEl.textContent = `${isTe ? translateMandiTerm(b.crop) : b.crop}${bTag}`;
          if (bestExpEl) {
            bestExpEl.textContent = `${b.reason} | ${b.economics?.profit_display || "no cost data"} (${b.economics?.price_display || "Mandi price unavailable"})`;
          }
          bannerEl.style.display = "flex";
        } else {
          if (bestNameEl) bestNameEl.textContent = isTe ? "అనుకూల పంట లేదు" : "No suitable crop matched";
          if (bestExpEl) {
            bestExpEl.textContent = isTe
              ? "ఎంచుకున్న పంటలు మీ ప్రాంతం/సీజన్/నీటి పరిస్థితులకు సరిపోలలేదు. పైన కారణాలు చూడండి."
              : "None of the selected crops matched documented suitability rules for your zone/season/water. See excluded reasons above.";
          }
          bannerEl.style.display = "flex";
        }
      }
    } catch (err) {
      console.error("Comparison execution error:", err);
      if (loading) loading.style.display = "none";
      if (tbody) {
        tbody.innerHTML = `
          <tr>
            <td colspan="14" style="text-align: center; color: var(--text-muted); padding: 20px;">
              <span style="color: #ef4444; font-weight: 600;"><i class="fa-solid fa-circle-exclamation"></i> Unable to evaluate documented crop suitability. Please try again.</span>
            </td>
          </tr>
        `;
      }
      if (bannerEl) bannerEl.style.display = "none";
    } finally {
      clearTimeout(timer);
    }
  });
}

function getDynamicGrowthStageAndMessage(cropName, suitabilityScore) {
  const isTe = currentLang === "te";
  const cropLower = String(cropName || "").toLowerCase();
  
  let stage = isTe ? "వృద్ది దశ (Vegetative)" : "Vegetative / Tillering";
  let message = isTe ? "పంట ఎదుగుదల బాగుంది. తగినంత నేల తేమ మరియు పోషకాలు ఉన్నాయి." : "Optimal crop growth. Adequate soil moisture and nutrients detected.";
  
  if (cropLower.includes("wheat") || cropLower.includes("chickpea") || cropLower.includes("mustard") || cropLower.includes("potato")) {
    // Rabi crops (sown in Nov-Dec)
    stage = isTe ? "ఆఫ్-సీజన్ (నాటలేదు)" : "Off-season (Not Sown)";
    message = isTe ? "రబీ పంట కాలం కాదు. అక్టోబర్-నవంబర్ లో విత్తనాలు నాటడానికి సిద్ధం చేయండి." : "Not in Rabi season. Prepare fields for sowing in October-November.";
  } else if (cropLower.includes("rice") || cropLower.includes("paddy")) {
    stage = isTe ? "వృద్ది దశ (Vegetative)" : "Vegetative / Tillering";
    message = suitabilityScore >= 80 
      ? (isTe ? "అద్భుతమైన నేల తేమ మరియు అనుకూలమైన వాతావరణం." : "Excellent soil moisture and highly favorable weather conditions.")
      : (isTe ? "తక్కువ వర్షపాతం కారణంగా నీటి తడులు అవసరం." : "Slight moisture stress due to lower seasonal rainfall; scheduling irrigation recommended.");
  } else if (cropLower.includes("groundnut") || cropLower.includes("maize")) {
    stage = isTe ? "పుష్పించే దశ (Flowering)" : "Flowering Stage";
    message = suitabilityScore >= 80
      ? (isTe ? "పంట పుష్పించే దశలో ఉంది. కీటకాల నివారణ చర్యలు చేపట్టండి." : "Crop is in flowering stage. Healthy vegetative index observed.")
      : (isTe ? "నేల pH మరియు పోషకాల లోపం గమనించబడింది." : "Sub-optimal soil pH and moisture stress detected in fields.");
  } else if (cropLower.includes("tomato") || cropLower.includes("chilli") || cropLower.includes("cotton") || cropLower.includes("grape") || cropLower.includes("apple")) {
    stage = isTe ? "కాయలు / పండ్లు కాసే దశ" : "Fruiting / Development";
    message = suitabilityScore >= 80
      ? (isTe ? "పంట ఆరోగ్యంగా అభివృద్ధి చెందుతోంది. తెగుళ్ల నివారణా చర్యలు చేపట్టండి." : "Fruit development active. Healthy crop canopy index.")
      : (isTe ? "తెగుళ్ల ముప్పు గమనించబడింది. పంట సంరక్షణ అవసరం." : "Moderate pest risk detected. Crop doctor diagnosis recommended.");
  }
  
  return { stage, message };
}

function computeRealisticFarmHealthScore(profile, weather, cropName, diseaseState) {
  const isTe = currentLang === "te";
  const kb = CROP_KNOWLEDGE_BASE[cropName] || null;
  const positivesEn = [];
  const positivesTe = [];
  const limitsEn = [];
  const limitsTe = [];

  // 1. Soil & pH (0..25)
  const rawSoil = String(profile?.soil_type || "").trim().toLowerCase();
  let soilPts = 11;
  if (!rawSoil || rawSoil === "unknown") {
    soilPts = 10;
    limitsEn.push("soil type missing");
    limitsTe.push("నేల రకం నమోదు కాలేదు");
  } else if (kb && kb.soil.includes(rawSoil)) {
    soilPts = 14;
    positivesEn.push(`${rawSoil} soil`);
    positivesTe.push(`${rawSoil} నేల`);
  } else if (rawSoil === "loamy" || rawSoil === "alluvial") {
    soilPts = 12;
  } else {
    soilPts = 7;
    limitsEn.push(`${rawSoil} soil is less ideal for ${cropName}`);
    limitsTe.push(`${rawSoil} నేల ${translateMandiTerm(cropName)} కి తక్కువ అనుకూలం`);
  }

  const rawPh = parseFloat(profile?.soil_ph);
  let phPts = 6;
  if (!Number.isFinite(rawPh)) {
    phPts = 6;
    limitsEn.push("soil pH missing");
    limitsTe.push("నేల pH లేదు");
  } else {
    const phMin = kb ? kb.phMin : 6.0;
    const phMax = kb ? kb.phMax : 7.5;
    if (rawPh >= phMin && rawPh <= phMax) {
      phPts = 10;
      positivesEn.push(`pH ${rawPh}`);
      positivesTe.push(`pH ${rawPh}`);
    } else {
      const dist = rawPh < phMin ? (phMin - rawPh) : (rawPh - phMax);
      phPts = Math.max(3, Math.round(10 - dist * 4));
      limitsEn.push(`pH ${rawPh} outside ${phMin}–${phMax}`);
      limitsTe.push(`pH ${rawPh} అనుకూల పరిధికి బయట ఉంది`);
    }
  }

  // 2. Water & Irrigation Fit (0..20)
  const waterAvail = String(profile?.water_availability || "").trim().toLowerCase();
  const irrig = String(profile?.irrigation_method || "").trim().toLowerCase();
  const req = kb ? kb.waterRequirement : "Medium";
  let waterPts = 11;
  if (!waterAvail) {
    waterPts = 10;
    limitsEn.push("water availability missing");
    limitsTe.push("నీటి వసతి వివరాలు లేవు");
  } else if ((req === "High" && waterAvail === "high") || (req === "Medium" && waterAvail !== "low") || (req === "Low")) {
    waterPts = waterAvail === "medium" && req === "Medium" ? 18 : 17;
    if (irrig === "drip" || irrig === "borewell") waterPts = Math.min(19, waterPts + 1);
    positivesEn.push(`${waterAvail} water`);
    positivesTe.push(`${waterAvail} నీరు`);
  } else {
    waterPts = waterAvail === "low" && req === "High" ? 7 : 12;
    limitsEn.push(`${waterAvail} water vs ${req.toLowerCase()} need`);
    limitsTe.push(`నీటి వసతి తక్కువగా ఉంది`);
  }

  // 3. Calendar Season & Sowing Status (0..20)
  const curMonth = new Date().getMonth();
  let curSeason = "Kharif";
  if (curMonth >= 10 || curMonth <= 2) curSeason = "Rabi";
  else if (curMonth >= 3 && curMonth <= 4) curSeason = "Zaid";
  const cropSeasons = kb?.seasons || ["Kharif", "Rabi"];
  const inSeason = cropSeasons.includes(curSeason);
  const isSown = Boolean(profile?.sowing_status === "sown" || profile?.sown === true || (profile?.sowing_date && String(profile.sowing_date).trim() !== ""));
  let seasonPts = 10;
  if (inSeason && isSown) {
    seasonPts = 19;
  } else if (inSeason) {
    seasonPts = 14;
    limitsEn.push("sowing date not recorded");
    limitsTe.push("విత్తన తేదీ నమోదు కాలేదు");
  } else {
    seasonPts = 10;
    limitsEn.push(`off-season (${curSeason})`);
    limitsTe.push(`ఆఫ్-సీజన్ (${curSeason})`);
  }

  // 4. Live Open-Meteo Weather & Moisture (0..20)
  let weatherPts = 12;
  const tempVal = Number.isFinite(parseFloat(weather?.temp)) ? parseFloat(weather.temp) : null;
  const humVal = Number.isFinite(parseFloat(weather?.humidity)) ? parseFloat(weather.humidity) : null;
  const rain7d = Number.isFinite(parseFloat(weather?.rainfall)) ? parseFloat(weather.rainfall) : null;
  if (tempVal === null) {
    weatherPts = 12;
    limitsEn.push("live weather unavailable");
    limitsTe.push("ప్రత్యక్ష వాతావరణం లేదు");
  } else {
    let tPts = 10;
    const tMin = kb ? kb.tempMin : 15;
    const tMax = kb ? kb.tempMax : 32;
    if (tempVal < tMin || tempVal > tMax) {
      const dist = tempVal < tMin ? (tMin - tempVal) : (tempVal - tMax);
      tPts = Math.max(3, Math.round(10 - dist * 0.9));
      limitsEn.push(`${Math.round(tempVal)}°C outside ideal ${tMin}–${tMax}°C`);
      limitsTe.push(`${Math.round(tempVal)}°C ఉష్ణోగ్రత అసమతుల్యత`);
    } else {
      positivesEn.push(`${Math.round(tempVal)}°C`);
      positivesTe.push(`${Math.round(tempVal)}°C`);
    }

    let mPts = 9;
    if (humVal !== null && humVal >= 78) {
      mPts -= humVal >= 85 ? 4 : 2;
      limitsEn.push(`${Math.round(humVal)}% high humidity`);
      limitsTe.push(`${Math.round(humVal)}% అధిక తేమ`);
    } else if (humVal !== null && humVal < 32) {
      mPts -= 2;
      limitsEn.push(`${Math.round(humVal)}% dry air`);
      limitsTe.push(`${Math.round(humVal)}% తక్కువ తేమ`);
    }
    if (rain7d !== null && rain7d > 80) {
      mPts -= 3;
      limitsEn.push(`${Math.round(rain7d)} mm heavy 7d rain`);
      limitsTe.push(`${Math.round(rain7d)} మి.మీ. భారీ వర్షం`);
    } else if (rain7d !== null && rain7d <= 1 && irrig === "rainfed") {
      mPts -= 3;
      limitsEn.push("dry 7-day rainfed window");
      limitsTe.push("వచ్చే 7 రోజుల్లో వర్షం లేదు");
    }
    weatherPts = tPts + Math.max(2, mPts);
  }

  // 5. Disease & Pest Risk (0..15)
  let riskPts = 14;
  const overallRisk = String(diseaseState?.overall_risk || "").toLowerCase();
  if (overallRisk === "high") {
    riskPts -= 7;
    limitsEn.push("high weather disease risk");
    limitsTe.push("అధిక తెగులు ముప్పు");
  } else if (overallRisk === "medium" || overallRisk === "moderate") {
    riskPts -= 3;
    limitsEn.push("moderate disease risk");
    limitsTe.push("మధ్యస్థ తెగులు ముప్పు");
  }
  try {
    const history = JSON.parse(localStorage.getItem("krushakseva_diagnosis_history") || "[]");
    const inc = history.filter(h => String(h.crop || "").toLowerCase().includes(cropName.toLowerCase()));
    if (inc.length > 0) {
      riskPts = Math.max(4, riskPts - Math.min(6, inc.length * 2));
      limitsEn.push(`${inc.length} recent disease scan(s)`);
      limitsTe.push(`${inc.length} వ్యాధి నివేదికలు`);
    }
  } catch (e) {}

  const totalScore = Math.max(15, Math.min(98, Math.round(soilPts + phPts + waterPts + seasonPts + weatherPts + riskPts)));
  const posSummaryEn = positivesEn.length ? `Good: ${positivesEn.slice(0, 3).join(", ")}.` : "";
  const limSummaryEn = limitsEn.length ? `Watch: ${limitsEn.slice(0, 3).join(", ")}.` : "Conditions well balanced.";
  const posSummaryTe = positivesTe.length ? `అనుకూలం: ${positivesTe.slice(0, 3).join(", ")}.` : "";
  const limSummaryTe = limitsTe.length ? `గమనిక: ${limitsTe.slice(0, 3).join(", ")}.` : "పరిస్థితులు సమతుల్యంగా ఉన్నాయి.";

  return {
    score: totalScore,
    reasonEn: [posSummaryEn, limSummaryEn].filter(Boolean).join(" "),
    reasonTe: [posSummaryTe, limSummaryTe].filter(Boolean).join(" "),
  };
}

async function loadFarmRiskAssessment(profile, lat, lon) {
  const isTe = currentLang === "te";
  
  const cropNameElem = document.getElementById("dash-crop-name");
  const stageElem = document.getElementById("dash-crop-stage");
  const yieldElem = document.getElementById("dash-crop-yield");
  const scoreElem = document.getElementById("healthScoreValue");
  const msgElem = document.getElementById("healthScoreMsg");
  const fillElem = document.querySelector(".status-gauge-bar .gauge-fill");
  const detailsContainer = document.querySelector(".status-details");

  // Calculate baseline parameters
  let cropName = profile.crop_type || "Rice";
  if (cropName.length > 0) {
    cropName = cropName.charAt(0).toUpperCase() + cropName.slice(1).toLowerCase();
  }

  const weather = latestWeatherState;
  const computed = computeRealisticFarmHealthScore(profile, weather, cropName, latestDiseaseRiskState);
  let healthScore = computed.score;
  let reasonEn = computed.reasonEn;
  let reasonTe = computed.reasonTe;

  try {
    // Always display the score & reason on the Dial!
    if (scoreElem) scoreElem.textContent = healthScore;
    if (msgElem) msgElem.textContent = isTe ? reasonTe : reasonEn;
    const gaugeRing = document.getElementById("healthGaugeRing");
    if (gaugeRing) {
      gaugeRing.style.borderTopColor = healthScore >= 75 ? "#34d399" : healthScore >= 50 ? "#fbbf24" : "#f87171";
    }
    const cropUpdatedEl = document.getElementById("cropHealthUpdatedAt");
    if (cropUpdatedEl) {
      const tStr = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      cropUpdatedEl.textContent = isTe ? `సమీక్ష: ${tStr}` : `Assessed ${tStr}`;
    }

    // 2. Check if crop exists in knowledge base for card details
    if (!CROP_KNOWLEDGE_BASE[cropName]) {
      throw new Error(`Crop ${cropName} not supported in knowledge base`);
    }

    const cropSeasons = CROP_KNOWLEDGE_BASE[cropName].seasons || ["Kharif"];
    
    // 3. Detect Season based on current date (August 2026 -> Kharif)
    const currentMonth = new Date().getMonth();
    let currentSeasonName = "Kharif"; // June to October
    if (currentMonth >= 10 || currentMonth <= 2) {
      currentSeasonName = "Rabi"; // November to March
    } else if (currentMonth >= 3 && currentMonth <= 4) {
      currentSeasonName = "Zaid"; // April to May
    }

    const isInSeason = cropSeasons.includes(currentSeasonName);
    const isSown = (profile.sowing_status === "sown" || profile.sown === true || (profile.sowing_date && profile.sowing_date !== ""));

    // 4. Generate recommendations for off-season or not-yet-sown crops
    let recommendationText = "";
    if (cropName === "Wheat") {
      recommendationText = isTe 
        ? "గోధుమ రబీ పంట. అక్టోబర్-నవంబర్‌లో ఉష్ణోగ్రతలు తగ్గినప్పుడు విత్తడం ప్రారంభించండి." 
        : "Wheat is a Rabi crop. Sowing window starts in October-November when temperatures drop.";
    } else if (cropName === "Chickpea" || cropName === "Mustard") {
      recommendationText = isTe 
        ? "ఇది రబీ పంట. అక్టోబర్-నవంబర్‌లో విత్తడం ప్రారంభమవుతుంది. పొలాన్ని సిద్ధం చేసి తేమను తనిఖీ చేయండి." 
        : "This is a Rabi crop. Sowing window starts in October-November. Prepare fields and check soil moisture.";
    } else {
      recommendationText = isTe 
        ? `${translateMandiTerm(cropName)} పంట విత్తే కాలం ${cropSeasons.join('/')}. దయచేసి విత్తన వివరాలను నమోదు చేయండి.` 
        : `${cropName} is compatible with ${cropSeasons.join('/')} season(s). Please prepare field and record sowing details to activate tracking.`;
    }

    if (!isInSeason || !isSown) {
      const primarySeason = cropSeasons[0] || "Kharif";
      const statusText = !isInSeason 
        ? (isTe ? "ఆఫ్-సీజన్" : "Off-season") 
        : (isTe ? "నాటలేదు" : "Not Sown");
      
      // Update Crop Health status card
      if (cropNameElem) {
        cropNameElem.textContent = translateMandiTerm(cropName);
      }
      if (stageElem) {
        stageElem.textContent = `${isTe ? "నాటలేదు" : "Not sown"} — ${primarySeason}`;
      }
      if (yieldElem) {
        yieldElem.textContent = isTe ? "విత్తనాలు నాటే వరకు అందుబాటులో లేదు" : "Not available until sowing/field data is recorded";
      }

      if (detailsContainer) {
        detailsContainer.innerHTML = `
          <div class="status-row"><span>${isTe ? "పంట:" : "Crop:"}</span><strong>${translateMandiTerm(cropName)}</strong></div>
          <div class="status-row"><span>${isTe ? "ఎదుగుదల దశ:" : "Growth Stage:"}</span><strong>${isTe ? "నాటలేదు" : "Not sown"} — ${primarySeason}</strong></div>
          <div class="status-row"><span>${isTe ? "స్థితి:" : "Status:"}</span><strong><span style="color: #ef4444; font-weight: 700;">${statusText}</span></strong></div>
          <div class="status-row" style="flex-direction: column; align-items: flex-start; gap: 4px;">
            <span>${isTe ? "అంచనా దిగుబడి:" : "Estimated Yield:"}</span>
            <strong style="font-weight: 500; font-size: 12px; color: var(--text-muted);">${isTe ? "విత్తనాలు నాటే వరకు అందుబాటులో లేదు" : "Not available until sowing/field data is recorded"}</strong>
          </div>
          <div style="margin-top: 10px; padding: 8px 12px; background: rgba(59,130,246,0.05); border-left: 3px solid #3b82f6; border-radius: 4px; font-size: 12px; line-height: 1.4; color: var(--text-main);">
            <strong>${isTe ? "సూచన:" : "Recommendation:"}</strong> ${recommendationText}
          </div>
        `;
      }

      if (fillElem) {
        fillElem.style.width = `0%`;
        fillElem.className = `gauge-fill`;
      }
      return;
    }

    // 5. In-season and sown: calculate and render dynamic calculations
    const suitabilityScore = healthScore;
    const landSize = parseFloat(profile.land_size_acres) || 5.0;
    const yieldRange = CropEngine.estimateYieldRange(cropName, suitabilityScore, landSize);
    const growthInfo = getDynamicGrowthStageAndMessage(cropName, suitabilityScore);

    let riskStatusEn = "Low Risk";
    let riskStatusTe = "తక్కువ ముప్పు";
    let riskColor = "#10b981"; // green
    
    if (suitabilityScore < 60) {
      riskStatusEn = "High Risk";
      riskStatusTe = "అధిక ముప్పు";
      riskColor = "#ef4444"; // red
    } else if (suitabilityScore < 80) {
      riskStatusEn = "Moderate Risk";
      riskStatusTe = "మధ్యస్థ ముప్పు";
      riskColor = "#eab308"; // yellow
    }

    const currentRiskStatus = isTe ? riskStatusTe : riskStatusEn;

    if (cropNameElem) {
      cropNameElem.textContent = translateMandiTerm(cropName);
    }
    if (stageElem) {
      stageElem.textContent = growthInfo.stage;
    }
    if (yieldElem) {
      yieldElem.innerHTML = `<span style="color: ${riskColor}; font-weight: 700;">${currentRiskStatus}</span> — ${isTe ? "అంచనా దిగుబడి" : "Est"}: ${yieldRange.expectedYieldMin.toFixed(0)}–${yieldRange.expectedYieldMax.toFixed(0)} Qtl`;
    }

    const diseaseRiskRow = (latestDiseaseRiskState && latestDiseaseRiskState.overall_risk && latestDiseaseRiskState.weather_mode !== "unavailable")
      ? `<div class="status-row"><span>${isTe ? "వ్యాధి ముప్పు:" : "Disease Risk:"}</span><strong style="color:${latestDiseaseRiskState.overall_risk === "High" ? "#ef4444" : latestDiseaseRiskState.overall_risk === "Medium" ? "#d97706" : "#10b981"};">${isTe ? (latestDiseaseRiskState.overall_risk_te || latestDiseaseRiskState.overall_risk) : latestDiseaseRiskState.overall_risk}</strong></div>`
      : "";

    if (detailsContainer) {
      detailsContainer.innerHTML = `
        <div class="status-row"><span data-translate-key="c_crop">${isTe ? "పంట:" : "Crop:"}</span><strong>${translateMandiTerm(cropName)}</strong></div>
        <div class="status-row"><span data-translate-key="c_growth_stage">${isTe ? "ఎదుగుదల దశ:" : "Growth Stage:"}</span><strong>${growthInfo.stage}</strong></div>
        <div class="status-row"><span data-translate-key="c_est_yield">${isTe ? "అంచనా దిగుబడి:" : "Estimated Yield:"}</span><strong><span style="color: ${riskColor}; font-weight: 700;">${currentRiskStatus}</span> — ${isTe ? "అంచనా దిగుబడి" : "Est"}: ${yieldRange.expectedYieldMin.toFixed(0)}–${yieldRange.expectedYieldMax.toFixed(0)} Qtl</strong></div>
        ${diseaseRiskRow}
      `;
    }

    if (fillElem) {
      fillElem.style.width = `${suitabilityScore}%`;
      fillElem.className = `gauge-fill ${suitabilityScore >= 80 ? "green-fill" : suitabilityScore >= 60 ? "yellow-fill" : "red-fill"}`;
    }

    // 6. Background API check with a 4s timeout AbortController
    const controller = new AbortController();
    const timeoutId = setTimeout(() => controller.abort(), 4000);
    const params = new URLSearchParams({
      lat, lon,
      crop_type: cropName,
      soil_type: profile.soil_type || "",
      soil_ph: profile.soil_ph || "",
      water_availability: profile.water_availability || "",
      irrigation_method: profile.irrigation_method || "",
      land_size_acres: profile.land_size_acres || ""
    });
    
    try {
      await fetch(`${BACKEND_URL}/api/field-health?${params}`, { signal: controller.signal });
    } catch (err) {
      console.log("Background field-health API check skipped or timed out:", err.message);
    } finally {
      clearTimeout(timeoutId);
    }

  } catch (err) {
    console.error("Risk assessment calculation failed:", err);
    
    if (scoreElem) scoreElem.textContent = healthScore;
    if (msgElem) msgElem.textContent = isTe ? reasonTe : reasonEn;

    // Graceful error fallback
    if (cropNameElem) {
      cropNameElem.textContent = translateMandiTerm(profile.crop_type || "Rice");
    }
    if (stageElem) {
      stageElem.textContent = isTe ? "డేటా అందుబాటులో లేదు" : "Data unavailable";
    }
    if (yieldElem) {
      yieldElem.textContent = isTe ? "ప్రమాద అంచనా అందుబాటులో లేదు" : "Risk assessment unavailable";
    }
    
    if (detailsContainer) {
      detailsContainer.innerHTML = `
        <div class="status-row"><span>${isTe ? "పంట:" : "Crop:"}</span><strong>${translateMandiTerm(profile.crop_type || "Rice")}</strong></div>
        <div class="status-row"><span>${isTe ? "ఎదుగుదల దశ:" : "Growth Stage:"}</span><strong>${isTe ? "డేటా అందుబాటులో లేదు" : "Data unavailable"}</strong></div>
        <div class="status-row"><span>${isTe ? "అంచనా దిగుబడి:" : "Estimated Yield:"}</span><strong>${isTe ? "ప్రమాద అంచనా అందుబాటులో లేదు" : "Risk assessment unavailable"}</strong></div>
      `;
    }

    if (fillElem) {
      fillElem.style.width = `0%`;
      fillElem.className = `gauge-fill`;
    }
  }
}
function setDashStatusPill(el, kind, label) {
  if (!el) return;
  el.className = `status-pill ${kind}`;
  el.textContent = label;
}

function formatShortTime(isoOrNull = null) {
  const d = isoOrNull ? new Date(isoOrNull) : new Date();
  if (Number.isNaN(d.getTime())) {
    return new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

// ---------- API LIVE FETCH WEATHER SERVICES ----------
async function fetchWeatherForCoordinates(lat, lon) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  const weatherBadge = document.getElementById("weatherSourceBadge");
  const weatherUpdatedEl = document.getElementById("weatherUpdatedAt");
  const alertsBadge = document.getElementById("climateAlertsBadge");
  const alertsUpdatedEl = document.getElementById("climateAlertsUpdatedAt");
  try {
    const res = await fetch(`${BACKEND_URL}/api/weather-alert?lat=${lat}&lon=${lon}&lang=${currentLang}`, {
      signal: controller.signal
    });
    const data = await res.json();
    if (res.ok && data.weather && !data.unavailable) {
      // Keep shared weather state synchronized with live API readings
      const weeklyRainMm = Array.isArray(data.forecast)
        ? data.forecast.reduce((sum, day) => sum + (parseFloat(day.rain_mm) || 0), 0)
        : null;
      const weatherMode = String(data.data_mode || "live").toLowerCase();
      const isCachedWeather = weatherMode === "cached" || weatherMode === "fallback" || Boolean(data.cached);
      const timeLabel = formatShortTime(data.cached_at || data.last_updated || null);

      setDashStatusPill(
        weatherBadge,
        isCachedWeather ? "pill-cached" : "pill-live",
        isCachedWeather
          ? (currentLang === "te" ? "నిల్వ డేటా" : "Cached Weather")
          : (currentLang === "te" ? "ప్రత్యక్ష Open-Meteo" : "Live Open-Meteo")
      );
      if (weatherUpdatedEl) {
        weatherUpdatedEl.textContent = isCachedWeather ? `Cached ${timeLabel}` : `Updated ${timeLabel}`;
      }
      setDashStatusPill(
        alertsBadge,
        isCachedWeather ? "pill-cached" : "pill-live",
        isCachedWeather
          ? (currentLang === "te" ? "నిల్వ ఆధారితం" : "From Cached Weather")
          : (currentLang === "te" ? "ప్రత్యక్ష అంచనా" : "Live Advisory")
      );
      if (alertsUpdatedEl) {
        alertsUpdatedEl.textContent = `Updated ${timeLabel}`;
      }

      latestWeatherState = {
        temp: Number.isFinite(parseFloat(data.weather.temp_c)) ? parseFloat(data.weather.temp_c) : (latestWeatherState?.temp ?? null),
        humidity: Number.isFinite(parseFloat(data.weather.humidity)) ? parseFloat(data.weather.humidity) : (latestWeatherState?.humidity ?? null),
        rainfall: weeklyRainMm !== null ? Math.round(weeklyRainMm) : (latestWeatherState?.rainfall ?? null),
        rain_prob: data.weather.rain_prob,
        condition: data.weather.condition,
        status: weatherMode
      };
      if (registeredFarmer) {
        loadFarmRiskAssessment(registeredFarmer, lat, lon);
      }

      // 1. Current Weather Details Card Update
      document.getElementById("dash-temp").textContent = Math.round(data.weather.temp_c);
      document.getElementById("dash-weather-condition").textContent = data.weather.condition;
      
      const iconContainer = document.getElementById("weather-icon-main");
      if (iconContainer) {
        iconContainer.innerHTML = `<i class="fa-solid ${data.weather.icon}"></i>`;
      }
      
      document.getElementById("dash-feels").textContent = `${Math.round(data.weather.feels_like)}°C`;
      document.getElementById("dash-humidity").textContent = `${data.weather.humidity}%`;
      document.getElementById("dash-wind").textContent = `${data.weather.wind_speed} km/h`;
      document.getElementById("dash-wind-dir").textContent = `${data.weather.wind_direction}°`;
      document.getElementById("dash-uv").textContent = data.weather.uv_index;
      document.getElementById("dash-visibility").textContent = `${(data.weather.visibility / 1000).toFixed(1)} km`;
      document.getElementById("dash-pressure").textContent = `${data.weather.pressure} hPa`;
      document.getElementById("dash-rain-prob").textContent = `${data.weather.rain_prob}%`;
      document.getElementById("dash-sunrise").textContent = data.weather.sunrise;
      document.getElementById("dash-sunset").textContent = data.weather.sunset;
      
      // 2. Render 7-Day forecast
      const forecastContainer = document.getElementById("weather-forecast-list");
      if (forecastContainer && data.forecast) {
        forecastContainer.innerHTML = "";
        data.forecast.forEach(day => {
          const parsedDate = day.date && !String(day.date).includes("T")
            ? new Date(`${day.date}T00:00:00`)
            : new Date(day.date);
          const dayNamesEn = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
          const dayNamesTe = ["ఆది", "సోమ", "మంగళ", "బుధ", "గురు", "శుక్ర", "శని"];
          const dayIdx = Number.isNaN(parsedDate.getTime()) ? 0 : parsedDate.getDay();
          const dayName = currentLang === "te" ? dayNamesTe[dayIdx] : dayNamesEn[dayIdx];
          const rainMmVal = Number.isFinite(parseFloat(day.rain_mm)) ? `${Math.round(parseFloat(day.rain_mm))} mm · ` : "";
          
          const dayCard = document.createElement("div");
          dayCard.className = "forecast-day-card";
          dayCard.style.cssText = "display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 10px 8px; background: var(--bg-card); border-radius: 10px; border: 1px solid var(--border-color); text-align: center;";
          dayCard.innerHTML = `
            <span class="day" style="font-weight:700; font-size:12px; color: var(--text-main);">${dayName}</span>
            <div class="icon" style="font-size:18px; color: var(--primary); margin: 4px 0;"><i class="fa-solid ${day.icon}"></i></div>
            <span class="temp" style="font-size:11.5px; font-weight:600; color: var(--text-main);">${Math.round(day.temp_max_c)}° / ${Math.round(day.temp_min_c)}°</span>
            <span style="font-size:10px; color: var(--text-muted);">${rainMmVal}${day.rain_prob}%</span>
          `;
          forecastContainer.appendChild(dayCard);
        });
      }
      
      // 3. Update Notifications alerts box (deduplicated alerts + suggestions)
      const alertBox = document.getElementById("dash-alerts-box");
      if (alertBox) {
        alertBox.innerHTML = "";
        const seenAdvice = new Set();

        if (data.alerts && data.alerts.length > 0) {
          data.alerts.forEach(alert => {
            const msgText = String(alert.message || "").trim();
            const normMsg = msgText.toLowerCase();
            if (normMsg) seenAdvice.add(normMsg);
            const li = document.createElement("li");
            li.className = "alert-item high-alert";
            li.innerHTML = `
              <i class="fa-solid fa-circle-exclamation"></i>
              <div class="alert-details">
                <strong>${msgText}</strong>
                <span>${currentLang === "te" ? "దయచేసి పొలంలో జాగ్రత్త చర్యలు తీసుకోండి." : "Monitor field moisture and adjust schedule accordingly."}</span>
              </div>
            `;
            alertBox.appendChild(li);
          });

          if (registeredFarmer) {
            triggerTwilioSevereAlerts(registeredFarmer.phone);
          }
        }

        if (data.suggestions && data.suggestions.length > 0) {
          data.suggestions.forEach(sug => {
            const cleanSug = String(sug || "").trim();
            const normSug = cleanSug.toLowerCase();
            if (!cleanSug || seenAdvice.has(normSug)) return;
            seenAdvice.add(normSug);
            const li = document.createElement("li");
            li.className = "alert-item info-alert";
            li.innerHTML = `
              <i class="fa-solid fa-circle-info"></i>
              <div class="alert-details">
                <strong>${currentLang === "te" ? "AI వ్యవసాయ సూచన" : "AI Farming Suggestion"}</strong>
                <span>${cleanSug}</span>
              </div>
            `;
            alertBox.appendChild(li);
          });
        }

        if (!alertBox.children.length) {
          alertBox.innerHTML = `
            <li class="alert-item info-alert">
              <i class="fa-solid fa-circle-check"></i>
              <div class="alert-details">
                <strong>${currentLang === "te" ? "ప్రస్తుతం తీవ్ర వాతావరణ హెచ్చరికలు లేవు" : "No severe weather alerts"}</strong>
                <span>${currentLang === "te" ? "మీ ప్రాంతంలో వాతావరణ పరిస్థితులు స్థిరంగా ఉన్నాయి." : "Weather conditions at your coordinates look stable today."}</span>
              </div>
            </li>
          `;
        }
      }
    } else {
      const timeLabel = formatShortTime();
      setDashStatusPill(weatherBadge, "pill-error", currentLang === "te" ? "అందుబాటులో లేదు" : "Unavailable");
      setDashStatusPill(alertsBadge, "pill-error", currentLang === "te" ? "అందుబాటులో లేదు" : "Unavailable");
      if (weatherUpdatedEl) weatherUpdatedEl.textContent = `Checked ${timeLabel}`;
      if (alertsUpdatedEl) alertsUpdatedEl.textContent = `Checked ${timeLabel}`;
      const condEl = document.getElementById("dash-weather-condition");
      if (condEl) {
        condEl.textContent = currentLang === "te"
          ? "వాతావరణ సమాచారం తాత్కాలికంగా అందుబాటులో లేదు"
          : "Weather data unavailable";
      }
      const fcEl = document.getElementById("weather-forecast-list");
      if (fcEl) {
        fcEl.innerHTML = `<div style="padding:10px; font-size:12px; color:var(--text-muted);">${currentLang === "te" ? "ప్రత్యక్ష వాతావరణ అంచనా అందుబాటులో లేదు." : "Live weather forecast unavailable right now."}</div>`;
      }
      const alertBox = document.getElementById("dash-alerts-box");
      if (alertBox) {
        alertBox.innerHTML = `<li class="alert-item info-alert"><i class="fa-solid fa-circle-exclamation"></i><div class="alert-details"><strong>${currentLang === "te" ? "వాతావరణ హెచ్చరికలు అందుబాటులో లేవు" : "Weather advisories unavailable"}</strong><span>${currentLang === "te" ? "Open-Meteo కనెక్ట్ అయిన తర్వాత హెచ్చరికలు కనిపిస్తాయి." : "Forecast advisories will appear once Open-Meteo responds."}</span></div></li>`;
      }
    }
  } catch (err) {
    console.warn("Could not load weather details:", err);
    const timeLabel = formatShortTime();
    setDashStatusPill(weatherBadge, "pill-error", currentLang === "te" ? "అందుబాటులో లేదు" : "Unavailable");
    setDashStatusPill(alertsBadge, "pill-error", currentLang === "te" ? "అందుబాటులో లేదు" : "Unavailable");
    if (weatherUpdatedEl) weatherUpdatedEl.textContent = `Checked ${timeLabel}`;
    if (alertsUpdatedEl) alertsUpdatedEl.textContent = `Checked ${timeLabel}`;
    const condEl = document.getElementById("dash-weather-condition");
    if (condEl) {
      condEl.textContent = currentLang === "te"
        ? "వాతావరణ సేవకు కనెక్ట్ కాలేదు"
        : "Weather service unavailable (timeout/offline)";
    }
    const alertBox = document.getElementById("dash-alerts-box");
    if (alertBox) {
      alertBox.innerHTML = `<li class="alert-item info-alert"><i class="fa-solid fa-circle-exclamation"></i><div class="alert-details"><strong>${currentLang === "te" ? "వాతావరణ సేవ ఆఫ్‌లైన్‌లో ఉంది" : "Weather service unreachable"}</strong><span>${currentLang === "te" ? "ప్రస్తుతం హెచ్చరికలను లోడ్ చేయలేకపోయాము." : "Could not reach Open-Meteo right now."}</span></div></li>`;
    }
  } finally {
    clearTimeout(timer);
  }
}

async function triggerTwilioSevereAlerts(phone) {
  if (!farmerSessionToken || !phone) return;
  try {
    const res = await fetch(`${BACKEND_URL}/api/trigger-alerts`, {
      method: "POST",
      headers: getFarmerAuthHeaders(),
      body: JSON.stringify({ phone: phone })
    });
    const result = await res.json();
    if (result.status === "dispatched") {
      console.log("Outbound Twilio severe weather alerts triggered successfully:", result);
    }
  } catch (err) {
    console.log("Error dispatching outbound calls/texts:", err);
  }
}

let lastAutoDiseaseSmsKey = null;

async function loadWeatherDiseaseRisk(lat, lon, crop = "", phone = "", sendSms = false) {
  const listEl = document.getElementById("dash-disease-risk-box");
  const modeBadge = document.getElementById("diseaseRiskWeatherModeBadge");
  const summaryEl = document.getElementById("diseaseRiskSummaryLine");
  const smsBtn = document.getElementById("sendDiseaseRiskSmsBtn");
  if (!listEl) return;

  const isTe = currentLang === "te";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);
  try {
    const query = new URLSearchParams({
      lat,
      lon,
      crop: crop || "",
      lang: currentLang,
      phone: phone || "",
      send_sms: sendSms ? "true" : "false"
    });
    const res = await fetch(`${BACKEND_URL}/api/disease-risk-alert?${query}`, { signal: controller.signal });
    if (!res.ok) throw new Error("Disease risk endpoint error");
    const data = await res.json();
    latestDiseaseRiskState = data;
    if (registeredFarmer) {
      loadFarmRiskAssessment(registeredFarmer, lat, lon);
    }

    if (modeBadge) {
      if (data.weather_mode === "live") {
        setDashStatusPill(modeBadge, "pill-live", isTe ? "ప్రత్యక్ష Open-Meteo" : "Live Open-Meteo");
      } else if (data.weather_mode === "unavailable") {
        setDashStatusPill(modeBadge, "pill-error", isTe ? "వాతావరణం అందుబాటులో లేదు" : "Weather Unavailable");
      } else {
        setDashStatusPill(modeBadge, "pill-cached", isTe ? "నిల్వ వాతావరణం" : "Cached Weather");
      }
    }

    const m = data.weather_metrics || {};
    const riskTime = formatShortTime();
    if (summaryEl) {
      if (data.weather_mode === "unavailable") {
        summaryEl.textContent = isTe
          ? `Open-Meteo వాతావరణ డేటా తాత్కాలికంగా అందుబాటులో లేదు — వ్యాధి ముప్పు అంచనా నిలిపివేయబడింది (${riskTime}).`
          : `Open-Meteo weather unavailable — disease risk assessment paused until live weather reconnects (${riskTime}).`;
      } else {
        const riskLabel = isTe ? data.overall_risk_te : `${data.overall_risk} Risk`;
        summaryEl.textContent = isTe
          ? `మొత్తం ముప్పు: ${riskLabel} | ఉష్ణోగ్రత: ${m.temp_c}°C, తేమ: ${m.humidity_pct}%, 7-రోజుల వర్షం: ${m.rain_7d_mm} మి.మీ. · ${riskTime}`
          : `Overall Risk: ${riskLabel} | Temp: ${m.temp_c}°C, Humidity: ${m.humidity_pct}%, 7-day Rain: ${m.rain_7d_mm} mm · Updated ${riskTime}`;
      }
    }

    const alerts = Array.isArray(data.alerts) ? data.alerts : [];
    listEl.innerHTML = "";
    alerts.forEach(item => {
      const li = document.createElement("li");
      const cls = item.risk_level === "High" ? "high-alert" : "info-alert";
      li.className = `alert-item ${cls}`;
      const badgeColor = item.risk_level === "High" ? "#ef4444" : item.risk_level === "Medium" ? "#d97706" : "#10b981";
      const riskTxt = isTe ? item.risk_level_te : item.risk_level;
      const factorsTxt = Array.isArray(item.triggered_factors) ? item.triggered_factors.join("; ") : "";
      li.innerHTML = `
        <i class="fa-solid ${item.risk_level === "High" ? "fa-biohazard" : "fa-shield-halved"}"></i>
        <div class="alert-details" style="width:100%;">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; flex-wrap:wrap;">
            <strong>${item.disease}</strong>
            <span style="background:${badgeColor}; color:#fff; padding:2px 8px; border-radius:99px; font-size:11px; font-weight:700;">${riskTxt}</span>
          </div>
          <span style="display:block; margin-top:4px;">${item.advice}</span>
          ${factorsTxt ? `<small style="display:block; margin-top:4px; opacity:0.8;">${factorsTxt} (${item.source_reference})</small>` : ""}
        </div>
      `;
      listEl.appendChild(li);
    });

    const hasHigh = alerts.some(a => a.risk_level === "High");
    if (smsBtn) {
      smsBtn.style.display = hasHigh && phone ? "inline-flex" : "none";
      smsBtn.onclick = () => loadWeatherDiseaseRisk(lat, lon, crop, phone, true);
    }

    // Automatically trigger high-risk SMS once per crop/location/session when Twilio is active
    const autoKey = `${phone}_${crop}_${data.overall_risk}`;
    if (!sendSms && hasHigh && phone && lastAutoDiseaseSmsKey !== autoKey) {
      lastAutoDiseaseSmsKey = autoKey;
      fetch(`${BACKEND_URL}/api/disease-risk-alert?${new URLSearchParams({ lat, lon, crop: crop || "", lang: currentLang, phone, send_sms: "true" })}`)
        .then(r => r.json())
        .then(resSms => {
          if (resSms.sms_dispatch) {
            console.log("High-risk disease SMS status:", resSms.sms_dispatch);
          }
        })
        .catch(() => {});
    }

    if (sendSms && data.sms_dispatch) {
      const d = data.sms_dispatch;
      if (d.status === "twilio_not_configured") {
        alert(isTe
          ? "అధిక ముప్పు SMS సిద్ధంగా ఉంది, కానీ .env లో Twilio వివరాలు లేవు."
          : "High-risk SMS prepared, but Twilio credentials are not configured in .env.");
      } else if (d.error) {
        alert(`SMS error: ${d.error}`);
      } else {
        alert(isTe
          ? `అధిక ముప్పు SMS హెచ్చరిక ${phone} కు పంపబడింది.`
          : `High-risk disease SMS alert sent to ${phone}.`);
      }
    }
  } catch (err) {
    console.warn("Could not load weather disease risk alerts:", err);
    if (summaryEl) {
      summaryEl.textContent = isTe
        ? "వాతావరణ తెగులు ముప్పు అంచనా అందుబాటులో లేదు."
        : "Weather-based disease risk assessment unavailable.";
    }
  } finally {
    clearTimeout(timer);
  }
}

function _formatExtensionOfficeHtml(payload) {
  if (!payload) return "";
  const office = payload.nearest_office || payload;
  const officeName = office.name || office.office_name || "";
  if (!officeName) return "";
  const isDemo = String(payload.source || office.source || "").toLowerCase().includes("mock");
  const demoTag = isDemo ? " <em>(demo data)</em>" : "";
  return `<strong>${officeName} (Distance ${office.distance_km} km)</strong>${demoTag}. Phone: <a href="tel:${office.phone}" style="color: var(--primary); text-decoration: none;">${office.phone}</a>`;
}

async function populateNearestExtensionOffice(elemId, lat, lon) {
  const el = document.getElementById(elemId);
  if (!el) return;
  try {
    const res = await fetch(`${BACKEND_URL}/api/extension-office?lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}`);
    if (!res.ok) return;
    const payload = await res.json();
    const html = _formatExtensionOfficeHtml(payload);
    if (html) {
      el.innerHTML = html;
    }
  } catch (err) {
    console.warn("Could not resolve nearest extension office:", err);
  }
}

let activeMandiData = null;
let mandiFiltersSyncedOnce = false;

function _ensureSelectOption(selectEl, value, labelText = null) {
  if (!selectEl || !value) return;
  const valLow = String(value).trim().toLowerCase();
  const existing = Array.from(selectEl.options).find(
    opt => opt.value.trim().toLowerCase() === valLow || opt.text.trim().toLowerCase() === valLow
  );
  if (existing) {
    selectEl.value = existing.value;
    return;
  }
  const opt = document.createElement("option");
  opt.value = String(value).trim();
  opt.textContent = labelText || String(value).trim();
  selectEl.appendChild(opt);
  selectEl.value = opt.value;
}

function _extractDistrictFromProfile(profile) {
  if (!profile) return "";
  if (profile.district && String(profile.district).trim()) {
    return String(profile.district).trim();
  }
  const rawLoc = String(profile.location || "");
  const parts = rawLoc.split(/[;,]/).map(s => s.trim()).filter(Boolean);
  for (const part of parts) {
    const low = part.toLowerCase();
    if (low === "andhra pradesh" || low === "telangana" || low === "india") continue;
    const cleaned = part.replace(/\b(urban|rural|mandal|district)\b/gi, "").trim();
    if (cleaned) return cleaned;
  }
  return "";
}

function syncMandiFiltersWithProfile(profile, forceReset = false) {
  if (!profile || (mandiFiltersSyncedOnce && !forceReset)) return;
  const marketSel = document.getElementById("filter-mandi-market");
  const commSel = document.getElementById("filter-mandi-commodity");
  const dist = _extractDistrictFromProfile(profile);
  const crop = String(profile.crop_type || "").trim();

  if (marketSel && dist) {
    _ensureSelectOption(marketSel, dist);
  }
  if (commSel && crop) {
    _ensureSelectOption(commSel, crop);
  }
  mandiFiltersSyncedOnce = true;
}

function _clearMarketTrendChart(noticeText) {
  if (marketTrendChartInstance) {
    marketTrendChartInstance.destroy();
    marketTrendChartInstance = null;
  }
  const notice = document.getElementById("marketChartNotice");
  if (notice) {
    notice.textContent = noticeText;
    notice.style.display = "block";
  }
}

function _renderRealOrInsufficientTrendChart(cropLabel, historyArray, marketsList) {
  const comparisonTitle = document.getElementById("marketComparisonTitle");
  const trendBadge = document.getElementById("marketTrendStatusBadge");
  const notice = document.getElementById("marketChartNotice");
  const cleanCrop = translateMandiTerm(cropLabel || "Crop");
  const isTe = currentLang === "te";
  const count = Array.isArray(historyArray) ? historyArray.length : 0;

  if (count >= 2) {
    if (comparisonTitle) {
      comparisonTitle.textContent = isTe
        ? `${cleanCrop} మండి ధరల చరిత్ర (₹ / క్వింటాల్)`
        : `${cleanCrop} Stored Mandi History (₹ / Quintal)`;
    }
    if (trendBadge) {
      setDashStatusPill(
        trendBadge,
        "pill-live",
        isTe
          ? `వాస్తవ చరిత్ర (${count} రోజులు · అంచనా కాదు)`
          : `Observed History (${count} days · Not a forecast)`
      );
    }
    if (notice) {
      notice.style.display = "block";
      notice.textContent = isTe
        ? "దిగువ రేఖ వాస్తవ AGMARKNET రికార్డుల ఆధారంగా గీయబడింది (భవిష్యత్ అంచనా కాదు)."
        : "Chart plots verified observed AGMARKNET records only (not a price forecast).";
    }
    updateMarketTrendChart(
      cropLabel || "Crop",
      historyArray.map(item => Number(item.price)),
      historyArray.map(item => item.date)
    );
    return;
  }

  if (comparisonTitle) {
    comparisonTitle.textContent = isTe
      ? `${cleanCrop} చారిత్రక ధరల ధోరణి`
      : `${cleanCrop} Historical Price Trend`;
  }
  if (trendBadge) {
    if (count === 0) {
      setDashStatusPill(
        trendBadge,
        "pill-error",
        isTe ? "చారిత్రక డేటా లేదు" : "No Historical Data"
      );
    } else {
      setDashStatusPill(
        trendBadge,
        "pill-cached",
        isTe ? "తగినంత డేటా లేదు (1 రోజు)" : "Insufficient History (1 day)"
      );
    }
  }
  const msg = count === 0
    ? (isTe
        ? `${cleanCrop} కు నిల్వ చేసిన చారిత్రక ధరల డేటా లేదు. రోజువారీ అధికారిక ఫీడ్ లేదా AGMARKNET CSV దిగుమతి ద్వారా ట్రెండ్ చార్ట్ రూపొందుతుంది.`
        : `No historical data available yet for ${cleanCrop}. Import an official AGMARKNET CSV or run daily fetches to build observed history.`)
    : (isTe
        ? `తగినంత చారిత్రక డేటా ఇంకా లేదు (${count} రోజు నిల్వ అయింది; ట్రెండ్ చార్ట్‌కు కనీసం 2 రోజులు, అంచనాకు 10 రోజులు అవసరం).`
        : `Insufficient historical data (${count} real day stored; minimum 2 real days required for trend chart and 10 days for forecasting).`);
  _clearMarketTrendChart(msg);
}

function filterMandiData() {
  const marketFilter = document.getElementById("filter-mandi-market")?.value || "All";
  const commodityFilter = document.getElementById("filter-mandi-commodity")?.value || "All";

  if (!activeMandiData) return;

  const isDemo = Boolean(activeMandiData.isDemo);
  const rawMarkets = Array.isArray(activeMandiData.nearest_markets) ? activeMandiData.nearest_markets : [];
  const filteredMarkets = rawMarkets.filter(m => {
    const matchMarket =
      marketFilter === "All" ||
      String(m.market || "").toLowerCase().includes(marketFilter.toLowerCase()) ||
      String(m.district || "").toLowerCase().includes(marketFilter.toLowerCase());
    const matchCommodity =
      commodityFilter === "All" ||
      String(m.commodity || activeMandiData.crop || "").toLowerCase().includes(commodityFilter.toLowerCase());
    return matchMarket && matchCommodity;
  });

  const marketBody = document.getElementById("market-prices-body");
  if (marketBody) {
    marketBody.innerHTML = "";
    const rowsToShow = filteredMarkets.length > 0 ? filteredMarkets : (!isDemo ? rawMarkets : []);
    if (rowsToShow.length === 0) {
      const msg = isDemo
        ? (currentLang === "te" ? "డెమో డేటా ఫిల్టర్‌కు సరిపోలలేదు." : "No demo rows match selected filter.")
        : (currentLang === "te" ? "ఎంచుకున్న మార్కెట్/పంటకు అధికారిక మండి రికార్డులు అందుబాటులో లేవు." : (activeMandiData.message || "No official mandi records available for selected filters."));
      marketBody.innerHTML = `<tr><td colspan="7" style="text-align:center; color:var(--text-muted);">${msg}</td></tr>`;
    } else {
      const reportedDate = rowsToShow[0]?.reported_date || "—";
      const sourceVal = activeMandiData.source || "AGMARKNET / data.gov.in";
      const priceSuffix = currentLang === "te" ? " / క్వింటాల్" : " / Quintal";
      rowsToShow.forEach(m => {
        const tr = document.createElement("tr");
        const area = [m.district, m.state].filter(Boolean).join(", ");
        const modal = Number(m.price ?? m.modal_price);
        const minimum = Number(m.min_price);
        const maximum = Number(m.max_price);
        tr.innerHTML = `
          <td>${translateMandiTerm(m.market)}${area ? `<br><small>${area}</small>` : ""}</td>
          <td>${translateMandiTerm(m.commodity || activeMandiData.crop)}</td>
          <td>${Number.isFinite(minimum) ? `₹${minimum.toLocaleString()} ${priceSuffix}` : "—"}</td>
          <td>${Number.isFinite(maximum) ? `₹${maximum.toLocaleString()} ${priceSuffix}` : "—"}</td>
          <td>${Number.isFinite(modal) ? `₹${modal.toLocaleString()} ${priceSuffix}` : "—"}</td>
          <td>${m.reported_date || reportedDate}</td>
          <td>${m.source || sourceVal}</td>
        `;
        marketBody.appendChild(tr);
      });
    }
  }

  const selectedCrop = commodityFilter === "All" ? (activeMandiData.crop || "All") : commodityFilter;
  const activeRows = filteredMarkets.length > 0 ? filteredMarkets : rawMarkets;
  const selectedMarket = marketFilter === "All" ? (activeRows[0]?.market || activeRows[0]?.district || "Andhra Pradesh") : marketFilter;

  if (isDemo) {
    let avgModal = 0;
    if (activeRows.length > 0) {
      const sum = activeRows.reduce((acc, curr) => acc + Number(curr.price ?? curr.modal_price), 0);
      avgModal = Math.round(sum / activeRows.length);
    }
    updateMandiInsights(selectedCrop, selectedMarket, avgModal, true);
    updateDemoMarketTrendChart(selectedCrop);
    return;
  }

  if (activeRows.length > 0) {
    const sum = activeRows.reduce((acc, curr) => acc + Number(curr.price ?? curr.modal_price), 0);
    const avgModal = Math.round(sum / activeRows.length);
    updateMandiInsights(selectedCrop, selectedMarket, avgModal, false, activeMandiData.last_updated_label || "");
  }
  _renderRealOrInsufficientTrendChart(selectedCrop, activeMandiData.history || [], activeRows);
}

function getDemoBasePriceForCrop(crop) {
  const c = String(crop || "").toLowerCase();
  if (c.includes("rice")) return 2200;
  if (c.includes("wheat")) return 2350;
  if (c.includes("maize")) return 2050;
  if (c.includes("groundnut")) return 6200;
  if (c.includes("cotton")) return 7000;
  if (c.includes("chilli")) return 15000;
  if (c.includes("tomato")) return 1000;
  if (c.includes("chickpea")) return 5200;
  if (c.includes("mustard")) return 5450;
  if (c.includes("potato")) return 1200;
  return 2500;
}

function getDemoMarketPrice(crop, market) {
  const basePrice = getDemoBasePriceForCrop(crop);
  const m = String(market || "").toLowerCase();
  let multiplier = 1.0;
  if (m.includes("nellore")) multiplier = 1.02;
  else if (m.includes("visakhapatnam")) multiplier = 0.98;
  else if (m.includes("guntur")) multiplier = 1.05;
  else if (m.includes("vijayawada")) multiplier = 1.01;
  else if (m.includes("kavali")) multiplier = 0.96;

  const modal = Math.round(basePrice * multiplier);
  const min = Math.round(modal * 0.92);
  const max = Math.round(modal * 1.08);
  return { min, max, modal };
}

function getFilteredOrGeneratedMarkets(marketFilter, commodityFilter) {
  const marketsList = ["Nellore", "Visakhapatnam", "Guntur", "Vijayawada", "Kavali"];
  const commoditiesList = ["Rice", "Wheat", "Maize", "Groundnut", "Cotton", "Tomato", "Chilli", "Chickpea", "Mustard", "Potato"];

  let targetMarkets = marketFilter === "All" ? marketsList : [marketFilter];
  let targetCommodities = commodityFilter === "All" ? commoditiesList : [commodityFilter];

  let list = [];
  targetMarkets.forEach(m => {
    targetCommodities.forEach(c => {
      const existing = MOCK_MANDI_DATA.find(item => item.market.toLowerCase() === m.toLowerCase() && item.commodity.toLowerCase() === c.toLowerCase());
      if (existing) {
        list.push({ ...existing });
      } else {
        const prices = getDemoMarketPrice(c, m);
        list.push({
          market: m,
          commodity: c,
          min_price: prices.min,
          max_price: prices.max,
          modal_price: prices.modal,
          district: m,
          state: "Andhra Pradesh"
        });
      }
    });
  });
  return list;
}

function updateMandiInsights(crop, market, modalPrice, isDemo, cachedLabel = "") {
  const insightsBox = document.querySelector(".price-insights-card");
  if (!insightsBox) return;

  const isTe = currentLang === "te";
  const formattedPrice = Number.isFinite(modalPrice) && modalPrice > 0 ? `₹${modalPrice.toLocaleString()}` : "—";

  let insightTitle = "";
  let insightText = "";
  let iconClass = "fa-solid fa-chart-line";

  if (isDemo) {
    insightTitle = isTe ? `${translateMandiTerm(crop)} మార్కెట్ విశ్లేషణ (DEMO)` : `${crop} Market Trend (DEMO)`;
    insightText = isTe
      ? `DEMO MODE: ${translateMandiTerm(market)} కొరకు డెమో సూచన విలువ ${formattedPrice}/క్వింటాల్ చూపబడింది (నిజమైన లైవ్ ధర కాదు).`
      : `DEMO MODE: Demonstration reference value ${formattedPrice}/Quintal shown for ${market} (not a live government price).`;
  } else {
    const suffix = cachedLabel ? ` (${cachedLabel})` : "";
    insightTitle = isTe ? `అధికారిక విశ్లేషణ: ${translateMandiTerm(crop)}${suffix}` : `Official Insight: ${crop}${suffix}`;
    insightText = isTe
      ? `నిల్వ/లైవ్ AGMARKNET డేటా ప్రకారం ${translateMandiTerm(market)} వద్ద క్వింటాలుకు ${formattedPrice} నమోదైంది.`
      : `AGMARKNET price for ${crop} in ${market} is ${formattedPrice}/Quintal${cachedLabel ? ` (${cachedLabel})` : ""}.`;
    iconClass = "fa-solid fa-circle-check";
  }

  insightsBox.innerHTML = `
    <h3>${isTe ? "మండి మార్కెట్ విశ్లేషణ" : "Mandi Market Insights"}</h3>
    <div class="insight-row">
      <div class="icon"><i class="${iconClass}" style="color: var(--primary);"></i></div>
      <div class="info">
        <strong>${insightTitle}</strong>
        <span>${insightText}</span>
      </div>
    </div>
  `;
}

function updateDemoMarketTrendChart(crop) {
  const basePrice = getDemoBasePriceForCrop(crop);
  const historyData = [];
  const labels = [];
  const now = new Date();

  for (let i = 29; i >= 0; i--) {
    const d = new Date(now);
    d.setDate(now.getDate() - i);
    labels.push(d.toISOString().slice(0, 10));

    const rand = getSeededRandom(`${crop}_mandi_hist_${i}`)();
    const price = Math.round(basePrice * (0.95 + rand * 0.1));
    historyData.push(price);
  }

  const comparisonTitle = document.getElementById("marketComparisonTitle");
  if (comparisonTitle) comparisonTitle.textContent = `${translateMandiTerm(crop)} Mandi Rate Trend (DEMO, ₹ / Quintal)`;

  const notice = document.getElementById("marketChartNotice");
  if (notice) {
    notice.textContent = currentLang === "te"
      ? "DEMO MODE: ఈ చారిత్రక ధరల ధోరణి కేవలం డెమో కోసం మాత్రమే."
      : "DEMO MODE: This 30-day curve is demonstration data and not real market history.";
    notice.style.display = "block";
  }

  updateMarketTrendChart(crop, historyData, labels);
}

let mandiFetchDebounce = null;
async function fetchMandiForFilter(crop, marketOrDistrict) {
  if (mandiFetchDebounce) clearTimeout(mandiFetchDebounce);
  mandiFetchDebounce = setTimeout(() => {
    const lat = registeredFarmer?.latitude || detectedLat || 14.4426;
    const lon = registeredFarmer?.longitude || detectedLon || 79.9865;
    const loc = registeredFarmer?.location || (marketOrDistrict ? `${marketOrDistrict}, Andhra Pradesh` : "Andhra Pradesh");
    loadMandiMarketData(crop || "All", lat, lon, loc, marketOrDistrict || "", marketOrDistrict || "");
  }, 250);
}

async function loadMandiMarketData(
  crop = "Rice",
  lat = 14.4426,
  lon = 79.9865,
  location = "",
  district = "",
  market = ""
) {
  const cleanCrop = crop || "All";
  const cacheKey = getMandiCacheKey(cleanCrop, district || market || location);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);

  try {
    const query = new URLSearchParams({
      crop: cleanCrop,
      lat: String(lat || 14.4426),
      lon: String(lon || 79.9865),
      location: location || "",
      district: district || "",
      market: market || ""
    });
    const res = await fetch(`${BACKEND_URL}/api/market-price?${query}`, {
      headers: getFarmerAuthHeaders(),
      signal: controller.signal
    });
    const data = await res.json();

    if (res.ok && data.available) {
      if (data.is_demo || data.data_mode === "demo") {
        showMandiFallbackDemoData(cleanCrop, data);
        return;
      }
      const history = Array.isArray(data.price_trend_30d) ? data.price_trend_30d : [];
      if (data.data_mode === "live") {
        saveMandiCache(cacheKey, data);
      }
      renderMandiPrices(data, data.data_mode === "cached" ? (data.last_updated || null) : null, history);
      return;
    }

    const message = getSafeMandiMessage(data.message);
    renderCachedMandiOrUnavailable(cacheKey, message, cleanCrop, data.price_trend_30d || []);
  } catch (err) {
    console.warn("Could not load mandi prices:", err);
    renderCachedMandiOrUnavailable(
      cacheKey,
      currentLang === "te"
        ? "అధికారిక మండి ధరలు తాత్కాలికంగా అందుబాటులో లేవు. దయచేసి మళ్ళీ ప్రయత్నించండి."
        : "Official mandi prices are temporarily unavailable. Please try again shortly.",
      cleanCrop,
      []
    );
  } finally {
    clearTimeout(timer);
  }
}

async function loadMandiForecast(cropOverride = null) {
  const horizonEl = document.getElementById("mandiForecastHorizon");
  const commodityEl = document.getElementById("filter-mandi-commodity");
  const marketEl = document.getElementById("filter-mandi-market");
  const badgeEl = document.getElementById("forecastSourceBadge");
  const sellTextEl = document.getElementById("bestSellEstimateText");
  const metricsEl = document.getElementById("forecastMetricsRow");

  const selectedCommodity = commodityEl && commodityEl.value !== "All" ? commodityEl.value : null;
  const crop = (cropOverride && cropOverride !== "All" ? cropOverride : null) || selectedCommodity || (registeredFarmer ? registeredFarmer.crop_type : "") || "Rice";
  const market = marketEl && marketEl.value !== "All" ? marketEl.value : (registeredFarmer?.district || "");
  const days = horizonEl ? parseInt(horizonEl.value, 10) || 14 : 14;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 8000);

  try {
    const params = new URLSearchParams({ crop, market, days, lang: currentLang });
    const res = await fetch(`${BACKEND_URL}/api/mandi-forecast?${params}`, {
      headers: getFarmerAuthHeaders(),
      signal: controller.signal
    });
    if (!res.ok) throw new Error("Forecast request failed");
    const data = await res.json();

    if (badgeEl) {
      const fcStatus = data.forecast_status || data.data_mode || "";
      if (fcStatus === "forecast_generated" || data.data_mode === "trained_model" || data.data_mode === "historical_csv_baseline" || data.data_mode === "historical_db_baseline") {
        badgeEl.textContent = data.source_label || data.model_type || "Forecast Generated (Estimate)";
        badgeEl.style.background = data.data_mode === "trained_model" ? "#dcfce7" : "#dbeafe";
        badgeEl.style.color = data.data_mode === "trained_model" ? "#166534" : "#1e40af";
      } else if (data.data_mode === "demo_fallback" || data.is_demo) {
        badgeEl.textContent = data.source_label || "DEMO Reference (Not a forecast)";
        badgeEl.style.background = "#fef3c7";
        badgeEl.style.color = "#92400e";
      } else if (fcStatus === "insufficient_history" || data.data_mode === "insufficient_history") {
        badgeEl.textContent = data.source_label || "Forecast Unavailable — Insufficient History";
        badgeEl.style.background = "#fef3c7";
        badgeEl.style.color = "#92400e";
      } else {
        badgeEl.textContent = data.source_label || "Forecast Unavailable — No Historical Data";
        badgeEl.style.background = "#fee2e2";
        badgeEl.style.color = "#991b1b";
      }
    }

    if (sellTextEl && data.best_sell_estimate) {
      sellTextEl.textContent = data.best_sell_estimate.message;
    }

    if (metricsEl) {
      if (data.metrics_available && data.metrics) {
        const m = data.metrics.model;
        const n = data.metrics.naive_baseline;
        const cutoffBadge = data.cutoff_date
          ? `<span style="padding:4px 8px; border-radius:6px; background:var(--bg-primary); border:1px solid var(--border-color);"><strong>${currentLang === "te" ? "కటాఫ్ తేదీ" : "Cutoff Date"}:</strong> ${data.cutoff_date}</span>`
          : "";
        metricsEl.innerHTML = `
          ${cutoffBadge}
          <span style="padding:4px 8px; border-radius:6px; background:var(--bg-primary); border:1px solid var(--border-color);"><strong>${data.model_type}:</strong> MAE ₹${m.mae} | MAPE ${m.mape_pct}%</span>
          <span style="padding:4px 8px; border-radius:6px; background:var(--bg-primary); border:1px solid var(--border-color);"><strong>${currentLang === "te" ? "నైవ్ బేస్‌లైన్" : "Naive Baseline"}:</strong> MAE ₹${n.mae} | MAPE ${n.mape_pct}%</span>
        `;
      } else if (data.data_mode === "demo_fallback" || data.is_demo) {
        metricsEl.textContent = currentLang === "te"
          ? "DEMO DATA: వాస్తవ AGMARKNET కటాఫ్ తేదీ మరియు MAE/MAPE ఇంకా లేవు."
          : "DEMO DATA: No real AGMARKNET history cutoff or MAE/MAPE exists yet (DEMO_MODE=true).";
      } else {
        const histCount = Array.isArray(data.history) ? data.history.length : 0;
        metricsEl.textContent = currentLang === "te"
          ? `తగినంత చారిత్రక డేటా ఇంకా లేదు (${histCount}/10 రోజులు). కనీసం 10 రోజుల వాస్తవ AGMARKNET డేటా అవసరం.`
          : `Not enough history yet (${histCount}/10 real days stored). At least 10 days of real AGMARKNET records are required for forecasting.`;
      }
    }

    renderMandiForecastChart(data);
  } catch (err) {
    console.warn("Mandi forecast load failed:", err);
    if (mandiForecastChartInstance) {
      mandiForecastChartInstance.destroy();
      mandiForecastChartInstance = null;
    }
    if (sellTextEl) {
      sellTextEl.textContent = currentLang === "te"
        ? "ధరల అంచనా తాత్కాలికంగా అందుబాటులో లేదు."
        : "Price forecast temporarily unavailable.";
    }
  } finally {
    clearTimeout(timer);
  }
}

function renderMandiForecastChart(data) {
  const canvas = document.getElementById("mandiForecastChart");
  if (!canvas || typeof Chart === "undefined") return;
  const ctx = canvas.getContext("2d");
  if (mandiForecastChartInstance) {
    mandiForecastChartInstance.destroy();
    mandiForecastChartInstance = null;
  }

  const history = Array.isArray(data.history) ? data.history : [];
  const forecast = Array.isArray(data.forecast) ? data.forecast : [];

  // Never draw a synthetic chart when no real history & no forecast exist
  if (history.length < 2 && forecast.length === 0) {
    return;
  }

  const labels = [...history.map(h => h.date), ...forecast.map(f => f.date)];
  const histSeries = [...history.map(h => h.price), ...forecast.map(() => null)];
  const datasets = [
    {
      label: currentLang === "te" ? "చారిత్రక ధర (₹/క్వింటాల్)" : "Historical Price (₹/Qtl)",
      data: histSeries,
      borderColor: "#10b981",
      backgroundColor: "rgba(16, 185, 129, 0.08)",
      fill: false,
      tension: 0.25,
      pointRadius: 2
    }
  ];

  if (forecast.length > 0) {
    const bridge = history.length ? [history[history.length - 1].price] : [];
    const fcPad = history.length > 1 ? Array(history.length - 1).fill(null) : [];
    const fcSeries = [...fcPad, ...bridge, ...forecast.map(f => f.yhat)];
    const upperSeries = [...fcPad, ...bridge, ...forecast.map(f => f.yhat_upper)];
    const lowerSeries = [...fcPad, ...bridge, ...forecast.map(f => f.yhat_lower)];

    datasets.push(
      {
        label: data.data_mode === "demo_fallback"
          ? (currentLang === "te" ? "డెమో సూచన వక్రరేఖ (అంచనా కాదు, ₹/క్వింటాల్)" : "DEMO Reference Curve (NOT a forecast, ₹/Qtl)")
          : (currentLang === "te" ? "అంచనా ధర (₹/క్వింటాల్)" : "Forecast Price (Estimate, ₹/Qtl)"),
        data: fcSeries,
        borderColor: "#0ea5e9",
        borderDash: [6, 4],
        fill: false,
        tension: 0.25,
        pointRadius: 2
      },
      {
        label: currentLang === "te" ? "గరిష్ట పరిధి" : "Upper Bound",
        data: upperSeries,
        borderColor: "rgba(14, 165, 233, 0.25)",
        borderDash: [2, 2],
        pointRadius: 0,
        fill: false
      },
      {
        label: currentLang === "te" ? "కనిష్ట పరిధి" : "Lower Bound",
        data: lowerSeries,
        borderColor: "rgba(14, 165, 233, 0.25)",
        borderDash: [2, 2],
        pointRadius: 0,
        fill: "-1",
        backgroundColor: "rgba(14, 165, 233, 0.08)"
      }
    );
  }

  mandiForecastChartInstance = new Chart(ctx, {
    type: "line",
    data: {
      labels,
      datasets
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false }
    }
  });
}

const forecastHorizonSelect = document.getElementById("mandiForecastHorizon");
if (forecastHorizonSelect) {
  forecastHorizonSelect.addEventListener("change", () => loadMandiForecast());
}
const mandiCommoditySelect = document.getElementById("filter-mandi-commodity");
if (mandiCommoditySelect) {
  mandiCommoditySelect.addEventListener("change", () => {
    const selCrop = mandiCommoditySelect.value;
    const selMarket = document.getElementById("filter-mandi-market")?.value || "All";
    fetchMandiForFilter(selCrop, selMarket === "All" ? "" : selMarket);
    loadMandiForecast();
  });
}
const mandiMarketSelect = document.getElementById("filter-mandi-market");
if (mandiMarketSelect) {
  mandiMarketSelect.addEventListener("change", () => {
    const selCrop = document.getElementById("filter-mandi-commodity")?.value || "All";
    const selMarket = mandiMarketSelect.value;
    fetchMandiForFilter(selCrop, selMarket === "All" ? "" : selMarket);
    loadMandiForecast();
  });
}

function getMandiCacheKey(crop, location) {
  return `krushakseva_mandi_cache_${String(crop).toLowerCase().trim()}_${String(location).toLowerCase().trim()}`;
}

function saveMandiCache(cacheKey, data) {
  try {
    if (!data || data.is_demo || data.data_mode !== "live") return { history: [] };
    const now = new Date();
    const previous = JSON.parse(localStorage.getItem(cacheKey) || "null") || {};
    const history = Array.isArray(data.price_trend_30d) && data.price_trend_30d.length
      ? data.price_trend_30d
      : (Array.isArray(previous.history) ? previous.history : []);
    const record = { data, verifiedAt: now.toISOString(), history: history.slice(-30) };
    localStorage.setItem(cacheKey, JSON.stringify(record));
    return record;
  } catch (err) {
    console.log("Could not cache official mandi prices:", err);
    return { history: [] };
  }
}

function renderCachedMandiOrUnavailable(cacheKey, message, crop, backendHistory = []) {
  try {
    const cached = JSON.parse(localStorage.getItem(cacheKey) || "null");
    const cacheAge = cached && Date.now() - new Date(cached.verifiedAt).getTime();
    if (cached && cached.data && !cached.data.is_demo && cacheAge >= 0 && cacheAge <= 7 * 24 * 60 * 60 * 1000) {
      renderMandiPrices(
        {
          ...cached.data,
          data_mode: "cached",
          last_updated_label: `last updated ${String(cached.verifiedAt).slice(0, 10)}`
        },
        cached.verifiedAt,
        backendHistory.length ? backendHistory : (cached.history || [])
      );
      return;
    }
  } catch (err) {
    console.log("Could not read cached mandi prices:", err);
  }
  showMandiUnavailableState(crop, message, backendHistory);
}

function showMandiUnavailableState(crop, message, history = []) {
  const isTe = currentLang === "te";
  const safeMsg = getSafeMandiMessage(message);

  activeMandiData = {
    crop: crop || "All",
    source: "Unavailable",
    isDemo: false,
    data_mode: "unavailable",
    message: safeMsg,
    nearest_markets: [],
    history: Array.isArray(history) ? history : []
  };

  setMandiStatus("unavailable");

  const warningBanner = document.getElementById("mandiWarningBanner");
  if (warningBanner) warningBanner.style.display = "none";

  const retryButton = document.getElementById("retryMandiPricesBtn");
  if (retryButton) retryButton.style.display = "inline-flex";

  const sourceEl = document.getElementById("marketDataSource");
  if (sourceEl) sourceEl.textContent = safeMsg;

  const marketBody = document.getElementById("market-prices-body");
  if (marketBody) {
    marketBody.innerHTML = `<tr><td colspan="7" style="text-align:center; padding:16px; color:var(--text-muted);">${safeMsg}</td></tr>`;
  }

  const dashBody = document.getElementById("dash-prices-body");
  if (dashBody) {
    dashBody.innerHTML = `<tr><td colspan="4" style="text-align:center; color:var(--text-muted);">${safeMsg}</td></tr>`;
  }
  const dashMandiBadge = document.getElementById("dashMandiStatusBadge");
  const dashMandiTime = document.getElementById("dashMandiUpdatedAt");
  setDashStatusPill(dashMandiBadge, "pill-error", isTe ? "అందుబాటులో లేదు" : "Unavailable");
  if (dashMandiTime) dashMandiTime.textContent = `Checked ${formatShortTime()}`;

  const insightsBox = document.querySelector(".price-insights-card");
  if (insightsBox) {
    insightsBox.innerHTML = `
      <h3>${isTe ? "మండి మార్కెట్ విశ్లేషణ" : "Mandi Market Insights"}</h3>
      <div class="insight-row">
        <div class="icon"><i class="fa-solid fa-circle-exclamation" style="color:#ef4444;"></i></div>
        <div class="info">
          <strong>${isTe ? "అధికారిక మండి ధరలు అందుబాటులో లేవు" : "Official Mandi Prices Unavailable"}</strong>
          <span>${safeMsg}</span>
        </div>
      </div>
    `;
  }

  _renderRealOrInsufficientTrendChart(crop, history, []);
}

function renderMandiPrices(data, cachedAt = null, history = []) {
  const warningBanner = document.getElementById("mandiWarningBanner");
  if (warningBanner) warningBanner.style.display = "none";

  const dateLabel = data.last_updated_label || (cachedAt ? `last updated ${String(cachedAt).slice(0, 10)}` : "");
  const isCached = data.data_mode === "cached" || data.data_mode === "historical" || Boolean(cachedAt);

  activeMandiData = {
    ...data,
    isDemo: false,
    last_updated_label: dateLabel,
    history: Array.isArray(history) ? history : (Array.isArray(data.price_trend_30d) ? data.price_trend_30d : [])
  };

  const freshness = isCached
    ? (currentLang === "te"
        ? `లైవ్ ఫీడ్ తాత్కాలికంగా అందుబాటులో లేదు. నిల్వ చేసిన వాస్తవ డేటా (${dateLabel}) చూపబడుతోంది.`
        : `Live feed temporarily unavailable. Showing cached real data (${dateLabel}).`)
    : (currentLang === "te"
        ? "ప్రత్యక్ష ప్రభుత్వ డేటా — తాజా అధికారిక రోజువారీ ధరలు."
        : "Live Government Data — latest official daily prices.");

  const body = document.getElementById("dash-prices-body");
  if (body) {
    body.innerHTML = "";
    const markets = Array.isArray(data.nearest_markets) ? data.nearest_markets.slice(0, 6) : [];
    markets.forEach(m => {
      const tr = document.createElement("tr");
      const area = [m.district, m.state].filter(Boolean).join(", ");
      const price = Number(m.price ?? m.modal_price);
      const dateTxt = m.reported_date || dateLabel || (isCached ? "Cached real price" : "Official daily price");
      tr.innerHTML = `<td>${translateMandiTerm(m.commodity || data.crop)}</td><td><strong>₹${price.toLocaleString()}</strong> / ${currentLang === "te" ? "క్వింటాల్" : "Qtl"}</td><td>${dateTxt}</td><td>${translateMandiTerm(m.market)}${area ? ` (${area})` : ""}</td>`;
      body.appendChild(tr);
    });
  }
  const dashMandiBadge = document.getElementById("dashMandiStatusBadge");
  const dashMandiTime = document.getElementById("dashMandiUpdatedAt");
  setDashStatusPill(
    dashMandiBadge,
    isCached ? "pill-cached" : "pill-live",
    isCached ? (currentLang === "te" ? "నిల్వ డేటా" : "Cached Data") : (currentLang === "te" ? "ప్రత్యక్ష AGMARKNET" : "Live AGMARKNET")
  );
  if (dashMandiTime) {
    dashMandiTime.textContent = dateLabel || `Updated ${formatShortTime(cachedAt)}`;
  }

  const source = document.getElementById("marketDataSource");
  if (source) source.textContent = `${freshness} Source: ${data.source || "AGMARKNET official data"}`;

  setMandiStatus(isCached ? "cached" : "live", dateLabel);

  const retryButton = document.getElementById("retryMandiPricesBtn");
  if (retryButton) retryButton.style.display = isCached ? "inline-flex" : "none";

  const insightsBox = document.querySelector(".price-insights-card");
  if (insightsBox) {
    insightsBox.innerHTML = `<h3>${currentLang === "te" ? "మండి మార్కెట్ విశ్లేషణ" : "Mandi Market Insights"}</h3><div class="insight-row"><div class="icon"><i class="fa-solid fa-circle-check"></i></div><div class="info"><strong>${isCached ? `Cached real official prices (${dateLabel})` : "Official daily prices loaded"}</strong><span>${freshness}</span></div></div>`;
  }

  filterMandiData();
}

function showMandiFallbackDemoData(crop, backendPayload = null) {
  const warningBanner = document.getElementById("mandiWarningBanner");
  if (warningBanner) {
    warningBanner.style.display = "block";
    warningBanner.textContent = currentLang === "te"
      ? "DEMO MODE (DEMO_MODE=true): దిగువ విలువలు డెమో సమాచారం మరియు ప్రత్యక్ష ధరలు కావు."
      : "DEMO MODE (DEMO_MODE=true): The values below are demonstration data and are not live prices.";
  }

  const demoRows = backendPayload && Array.isArray(backendPayload.nearest_markets) && backendPayload.nearest_markets.length
    ? backendPayload.nearest_markets
    : MOCK_MANDI_DATA.map(m => ({
        market: m.market,
        commodity: m.commodity,
        min_price: m.min_price,
        max_price: m.max_price,
        modal_price: m.modal_price,
        district: m.district,
        state: m.state,
        reported_date: "DEMO",
        source: "DEMO data"
      }));

  activeMandiData = {
    crop: crop,
    source: "DEMO data (DEMO_MODE=true)",
    isDemo: true,
    nearest_markets: demoRows
  };

  const body = document.getElementById("dash-prices-body");
  if (body) {
    body.innerHTML = "";
    const relevantDemo = demoRows.filter(m => String(m.commodity || "").toLowerCase().includes(String(crop || "").toLowerCase()));
    const rows = (relevantDemo.length ? relevantDemo : demoRows).slice(0, 6);
    rows.forEach(m => {
      const tr = document.createElement("tr");
      const area = [m.district, m.state].filter(Boolean).join(", ");
      tr.innerHTML = `<td>${translateMandiTerm(m.commodity)}</td><td><strong>₹${Number(m.modal_price).toLocaleString()}</strong> / ${currentLang === "te" ? "క్వింటాల్" : "Qtl"}</td><td>DEMO price</td><td>${translateMandiTerm(m.market)}${area ? ` (${area})` : ""}</td>`;
      body.appendChild(tr);
    });
  }
  const dashMandiBadge = document.getElementById("dashMandiStatusBadge");
  const dashMandiTime = document.getElementById("dashMandiUpdatedAt");
  setDashStatusPill(dashMandiBadge, "pill-cached", currentLang === "te" ? "DEMO డేటా" : "DEMO Data");
  if (dashMandiTime) dashMandiTime.textContent = "DEMO_MODE=true";

  const source = document.getElementById("marketDataSource");
  if (source) {
    source.textContent = currentLang === "te"
      ? "DEMO MODE సక్రియంగా ఉంది (DEMO_MODE=true). నిజమైన ప్రభుత్వ ధరలు కావు."
      : "DEMO MODE active (DEMO_MODE=true). Showing labeled demonstration market data.";
  }

  setMandiStatus("demo");

  const retryButton = document.getElementById("retryMandiPricesBtn");
  if (retryButton) retryButton.style.display = "inline-flex";

  filterMandiData();
}

function setMandiStatus(status, dateLabel = "") {
  const badge = document.getElementById("marketDataStatus");
  if (!badge) return;
  if (status === "live") {
    badge.textContent = currentLang === "te" ? "🟢 ప్రత్యక్ష ప్రభుత్వ డేటా" : "🟢 Live Government Data";
    badge.style.background = "#dcfce7";
    badge.style.color = "#166534";
  } else if (status === "cached" || status === "historical") {
    const suffix = dateLabel ? ` · ${dateLabel}` : "";
    badge.textContent = currentLang === "te" ? `🟡 నిల్వ చేసిన వాస్తవ డేటా${suffix}` : `🟡 Cached Real Data${suffix}`;
    badge.style.background = "#fef3c7";
    badge.style.color = "#92400e";
  } else if (status === "demo") {
    badge.textContent = currentLang === "te" ? "🟡 DEMO డేటా (DEMO_MODE=true)" : "🟡 DEMO Market Data (DEMO_MODE=true)";
    badge.style.background = "rgba(100, 116, 139, 0.1)";
    badge.style.color = "#64748b";
  } else {
    badge.textContent = currentLang === "te" ? "🔴 మండి సమాచారం అందుబాటులో లేదు" : "🔴 Mandi Data Unavailable";
    badge.style.background = "#fee2e2";
    badge.style.color = "#991b1b";
  }
}

function getSafeMandiMessage(message) {
  return message && !/(timeout|connectionpool|host=|traceback|exception|read timed out)/i.test(message)
    ? message
    : "Official mandi prices are temporarily unavailable. Please try again shortly.";
}

const retryMandiPricesBtn = document.getElementById("retryMandiPricesBtn");
if (retryMandiPricesBtn) {
  retryMandiPricesBtn.addEventListener("click", () => {
    const marketSel = document.getElementById("filter-mandi-market");
    const commSel = document.getElementById("filter-mandi-commodity");
    const cropVal = (commSel && commSel.value !== "All" ? commSel.value : "") || (registeredFarmer?.crop_type) || "All";
    const mktVal = marketSel && marketSel.value !== "All" ? marketSel.value : "";
    retryMandiPricesBtn.disabled = true;
    retryMandiPricesBtn.textContent = currentLang === "te" ? "ధరలను రిఫ్రెష్ చేస్తోంది..." : "Refreshing official prices...";
    loadMandiMarketData(
      cropVal,
      registeredFarmer?.latitude || detectedLat || 14.4426,
      registeredFarmer?.longitude || detectedLon || 79.9865,
      registeredFarmer?.location || "",
      mktVal || (registeredFarmer?.district || ""),
      mktVal
    ).finally(() => {
      retryMandiPricesBtn.disabled = false;
      retryMandiPricesBtn.innerHTML = currentLang === "te" ? '<i class="fa-solid fa-rotate"></i> మళ్ళీ ప్రయత్నించండి' : '<i class="fa-solid fa-rotate"></i> Retry official prices';
    });
  });
}

const uploadMandiCsvBtn = document.getElementById("uploadMandiCsvBtn");
const mandiCsvFileInput = document.getElementById("mandiCsvFileInput");
if (uploadMandiCsvBtn && mandiCsvFileInput) {
  uploadMandiCsvBtn.addEventListener("click", () => mandiCsvFileInput.click());
  mandiCsvFileInput.addEventListener("change", async () => {
    const file = mandiCsvFileInput.files?.[0];
    if (!file) return;
    uploadMandiCsvBtn.disabled = true;
    const origHtml = uploadMandiCsvBtn.innerHTML;
    uploadMandiCsvBtn.textContent = currentLang === "te" ? "CSV లోడ్ అవుతోంది..." : "Importing CSV...";
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch(`${BACKEND_URL}/api/mandi/import-csv`, { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        alert(data.error || "Failed to import CSV.");
        return;
      }
      const marketSel = document.getElementById("filter-mandi-market");
      const commSel = document.getElementById("filter-mandi-commodity");
      const cropVal = (commSel && commSel.value !== "All" ? commSel.value : "") || (registeredFarmer?.crop_type) || "All";
      const mktVal = marketSel && marketSel.value !== "All" ? marketSel.value : "";
      await loadMandiMarketData(
        cropVal,
        registeredFarmer?.latitude || detectedLat || 14.4426,
        registeredFarmer?.longitude || detectedLon || 79.9865,
        registeredFarmer?.location || "",
        mktVal || (registeredFarmer?.district || ""),
        mktVal
      );
      loadMandiForecast(cropVal === "All" ? (registeredFarmer?.crop_type || "Rice") : cropVal);
      const skippedMsg = data.rejected_count ? ` (${data.rejected_count} invalid rows skipped)` : "";
      const dateSpanMsg = data.distinct_dates ? ` across ${data.distinct_dates} day(s)` : "";
      alert(currentLang === "te"
        ? `${data.imported_count} అధికారిక మండి రికార్డులు (${data.distinct_dates || 1} రోజులు) లోడ్ అయ్యాయి!`
        : `Imported ${data.imported_count} official mandi records${dateSpanMsg}${skippedMsg}!`);
    } catch (err) {
      alert("CSV import error: " + err.message);
    } finally {
      uploadMandiCsvBtn.disabled = false;
      uploadMandiCsvBtn.innerHTML = origHtml;
      mandiCsvFileInput.value = "";
    }
  });
}

// ---------- AI PROFIT CALCULATOR STATE ----------
const calculateProfitBtn = document.getElementById("calculateProfitBtn");
if (calculateProfitBtn) {
  calculateProfitBtn.addEventListener("click", async () => {
    const acresInputEl = document.getElementById("calc-acres");
    const rawAcres = acresInputEl ? parseFloat(acresInputEl.value) : NaN;
    const acres = Number.isFinite(rawAcres) && rawAcres > 0
      ? rawAcres
      : (parseFloat(registeredFarmer?.land_size_acres) || null);
    const body = document.getElementById("calc-results-body");
    const assumptionsBox = document.getElementById("profitAssumptionsBox");
    if (!body) return;

    const isTe = currentLang === "te";
    if (!acres || acres <= 0) {
      body.innerHTML = `<tr><td colspan="9" style="text-align:center; padding:16px; color:#b45309;">${isTe ? "దయచేసి భూమి విస్తీర్ణం (ఎకరాలు) నమోదు చేయండి లేదా మీ ప్రొఫైల్ పూర్తి చేయండి." : "Please enter land size (acres) or save it in your profile to calculate total crop profit."}</td></tr>`;
      if (assumptionsBox) assumptionsBox.style.display = "none";
      return;
    }

    const activeSeason = document.getElementById("calc-season")?.value || registeredFarmer?.season || "";
    const customCostVal = parseFloat(document.getElementById("calc-custom-cost")?.value);
    const customYieldVal = parseFloat(document.getElementById("calc-custom-yield")?.value);
    const customOutputVal = parseFloat(document.getElementById("calc-custom-output")?.value);
    const customPriceVal = parseFloat(document.getElementById("calc-custom-price")?.value);
    body.innerHTML = `<tr><td colspan="9" style="text-align:center; padding:16px; color:var(--text-muted);">${isTe ? "లైవ్ మండి ధరలు & వాతావరణ దిగుబడితో లెక్కిస్తోంది..." : "Fetching live day mandi prices & computing weather-adjusted profit..."}</td></tr>`;

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);

    try {
      const res = await fetch(`${BACKEND_URL}/api/advisor/profit`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...getFarmerAuthHeaders()
        },
        body: JSON.stringify({
          acres,
          season: activeSeason,
          location: registeredFarmer?.location || detectedLocationName || "",
          district: registeredFarmer?.district || "",
          soil_type: registeredFarmer?.soil_type || "",
          soil_ph: registeredFarmer?.soil_ph ?? "",
          water_availability: registeredFarmer?.water_availability || "",
          lat: registeredFarmer?.latitude ?? detectedLat ?? null,
          lon: registeredFarmer?.longitude ?? detectedLon ?? null,
          custom_cost_per_acre: Number.isFinite(customCostVal) && customCostVal > 0 ? customCostVal : null,
          custom_yield_qtl_per_acre: Number.isFinite(customYieldVal) && customYieldVal > 0 ? customYieldVal : null,
          custom_output_qtl: Number.isFinite(customOutputVal) && customOutputVal > 0 ? customOutputVal : null,
          custom_price_per_qtl: Number.isFinite(customPriceVal) && customPriceVal > 0 ? customPriceVal : null,
          lang: currentLang
        }),
        signal: controller.signal
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Profit evaluation failed");

      const allCrops = Array.isArray(data.all_crops) ? data.all_crops : [];
      const bestCrop = data.best_crop;

      body.innerHTML = "";
      if (allCrops.length === 0) {
        body.innerHTML = `<tr><td colspan="9" style="text-align:center; padding:16px; color:var(--text-muted);">No crops returned.</td></tr>`;
        return;
      }

      // Suitable crops ordered first by score, unsuitable listed honestly afterwards with reason
      const ordered = [...(data.recommended_crops || []), ...(data.excluded_crops || [])];

      ordered.forEach(item => {
        const econ = item.economics || {};
        const tr = document.createElement("tr");
        const isBest = bestCrop && bestCrop.crop === item.crop && item.suitable;
        if (isBest) {
          tr.className = "best-performer";
          tr.style.cssText = "background-color: var(--primary-glow); border-left: 4px solid var(--primary);";
        } else if (!item.suitable) {
          tr.style.opacity = "0.78";
        }

        const cropNameTranslated = isTe ? translateMandiTerm(item.crop) : item.crop;
        const winnerSuffix = isBest ? (isTe ? " 🏆 (అనుకూల ఎంపిక)" : " 🏆 (Suitable choice)") : "";
        const verTag = `<small style="display:inline-block; margin-left:4px; padding:1px 5px; border-radius:4px; background:#fef3c7; color:#92400e;">${item.verification_status || "UNVERIFIED"}</small>`;
        const suitCell = item.suitable
          ? `<span style="color:#15803d; font-weight:600;">✓ Suitable (${item.suitability_score}%)</span>`
          : `<span style="color:#b91c1c; font-weight:600;">✕ Not Suitable</span><br><small>${item.reason}</small>`;

        const profitCellStyle = item.suitable
          ? "font-weight:600;"
          : "font-weight:500; color:var(--text-muted);";
        const rangeCellStyle = item.suitable
          ? "font-weight:600; color: var(--primary);"
          : "color:var(--text-muted);";
        const priceCell = item.suitable
          ? `<strong>${econ.price_display || "Mandi price unavailable"}</strong><br><small style="color:var(--text-muted);">${econ.price_source || ""}</small>`
          : `<span style="color:var(--text-muted);">—</span>`;

        tr.innerHTML = `
          <td><strong>${item.icon || "🌱"} ${cropNameTranslated}${winnerSuffix}</strong> ${verTag}</td>
          <td style="font-size:11px;">${suitCell}</td>
          <td style="font-size:11px;">${priceCell}</td>
          <td>${econ.cost_display || "no cost data"}</td>
          <td>${econ.yield_display || "no cost data"}</td>
          <td>${econ.revenue_display || "no cost data"}</td>
          <td class="${item.suitable ? "net-profit-val" : ""}" style="${profitCellStyle}">${econ.profit_display || "no cost data"}</td>
          <td style="${rangeCellStyle}">${econ.profit_range_display || "no cost data"}</td>
          <td>${econ.margin_display || "no cost data"}</td>
        `;
        body.appendChild(tr);
      });

      const bEcon = bestCrop?.economics || {};
      const wxTxt = data.weather_context
        ? ` | Open-Meteo: ${data.weather_context.temp_c ?? "--"}°C, ${data.weather_context.rainfall_7d_mm ?? "--"}mm 7d rain`
        : "";
      const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      setTxt("breakdown-land", `${acres} ${isTe ? "ఎకరాలు" : "acres"}`);
      setTxt("breakdown-season", `${activeSeason || "—"}${wxTxt}`);
      setTxt("breakdown-crop", bestCrop ? `${isTe ? translateMandiTerm(bestCrop.crop) : bestCrop.crop} (${bestCrop.verification_status})` : "No suitable crop");
      setTxt("breakdown-yield", bEcon.yield_display || "no cost data");
      setTxt("breakdown-price", `${bEcon.price_display || "Mandi price unavailable"}${bEcon.price_source ? ` — ${bEcon.price_source}` : ""}`);
      setTxt("breakdown-cost", bEcon.cost_display || "no cost data");
      setTxt("breakdown-revenue", bEcon.revenue_display || "no cost data");
      setTxt("breakdown-profit", bEcon.profit_display || "no cost data");
      setTxt("breakdown-range", bEcon.profit_range_display || "no cost data");
      setTxt(
        "breakdown-source",
        bEcon.source
          ? `${bEcon.source} (${bEcon.year || "n/a"}) + ${bEcon.price_source || "AGMARKNET"}`
          : "data/crop_suitability.csv (UNVERIFIED) & data/crop_economics.csv (no cost data)"
      );
    } catch (err) {
      console.error("Profit evaluation error:", err);
      body.innerHTML = `<tr><td colspan="9" style="text-align:center; padding:16px; color:#b91c1c;">Failed to evaluate crop profit. Please retry.</td></tr>`;
    } finally {
      clearTimeout(timer);
    }
  });
}

const useRefEstimatesBtn = document.getElementById("useRefEstimatesBtn");
if (useRefEstimatesBtn) {
  useRefEstimatesBtn.addEventListener("click", () => {
    const isTe = currentLang === "te";
    const acresInputEl = document.getElementById("calc-acres");
    const rawAcres = acresInputEl ? parseFloat(acresInputEl.value) : NaN;
    const acres = Number.isFinite(rawAcres) && rawAcres > 0
      ? rawAcres
      : (parseFloat(registeredFarmer?.land_size_acres) || 1.0);
    if (acresInputEl && !acresInputEl.value) acresInputEl.value = acres;
    const activeSeasonRaw = document.getElementById("calc-season")?.value || registeredFarmer?.season || "kharif";
    const activeSeason = activeSeasonRaw.charAt(0).toUpperCase() + activeSeasonRaw.slice(1).toLowerCase();
    const customCostVal = parseFloat(document.getElementById("calc-custom-cost")?.value);
    const customYieldVal = parseFloat(document.getElementById("calc-custom-yield")?.value);
    const customPriceVal = parseFloat(document.getElementById("calc-custom-price")?.value);
    const body = document.getElementById("calc-results-body");
    const assumptionsBox = document.getElementById("profitAssumptionsBox");
    if (!body) return;

    const weather = latestWeatherState || { temp: 28, humidity: 70, rainfall: 800 };
    const profile = { ...(registeredFarmer || {}), season: activeSeason, land_size_acres: acres };
    const evals = Object.keys(CROP_SEASONAL_DATA)
      .map(crop => {
        const mPrice = Number.isFinite(customPriceVal) && customPriceVal > 0 ? customPriceVal : getMandiPriceForCrop(crop);
        const ev = CropEngine.evaluateCrop(crop, profile, weather, mPrice, acres);
        if (Number.isFinite(customCostVal) && customCostVal > 0 && Number.isFinite(customYieldVal) && customYieldVal > 0) {
          const yMin = Math.round(customYieldVal * 0.9 * acres * 10) / 10;
          const yMax = Math.round(customYieldVal * 1.1 * acres * 10) / 10;
          const tCost = Math.round(customCostVal * acres);
          const rMin = Math.round(yMin * mPrice);
          const rMax = Math.round(yMax * mPrice);
          const pMin = rMin - tCost;
          const pMax = rMax - tCost;
          ev.yieldRange = { expectedYieldMin: yMin, expectedYieldMax: yMax };
          ev.financials = {
            costPerAcre: customCostVal,
            totalCost: tCost,
            revenueMin: rMin,
            revenueMax: rMax,
            profitMin: pMin,
            profitMax: pMax,
            profitMarginMin: rMin > 0 ? Number(((pMin / rMin) * 100).toFixed(1)) : 0,
            profitMarginMax: rMax > 0 ? Number(((pMax / rMax) * 100).toFixed(1)) : 0,
            profitRangeMin: Math.round(rMin * 0.95 * 0.9 - tCost * 1.05),
            profitRangeMax: Math.round(rMax * 1.05 * 1.1 - tCost * 0.95),
          };
        }
        return ev;
      })
      .sort((a, b) => b.financials.profitMax - a.financials.profitMax);

    body.innerHTML = "";
    evals.forEach((ev, idx) => {
      const fin = ev.financials;
      const tr = document.createElement("tr");
      const isBest = idx === 0;
      if (isBest) {
        tr.className = "best-performer";
        tr.style.cssText = "background-color: var(--primary-glow); border-left: 4px solid var(--primary);";
      }
      tr.innerHTML = `
        <td><strong>${ev.icon || "🌱"} ${isTe ? translateMandiTerm(ev.crop) : ev.crop}${isBest ? " 🏆" : ""}</strong> <small style="display:inline-block; margin-left:4px; padding:1px 5px; border-radius:4px; background:#fef3c7; color:#92400e;">UNVERIFIED ESTIMATE</small></td>
        <td style="font-size:11px;"><span style="color:#15803d; font-weight:600;">${ev.suitability}% Match</span></td>
        <td>₹${fin.totalCost.toLocaleString()}</td>
        <td>${ev.yieldRange.expectedYieldMin}–${ev.yieldRange.expectedYieldMax} Qtl</td>
        <td>₹${fin.revenueMin.toLocaleString()}–₹${fin.revenueMax.toLocaleString()}</td>
        <td class="net-profit-val" style="font-weight:600;">₹${fin.profitMin.toLocaleString()}–₹${fin.profitMax.toLocaleString()}</td>
        <td style="font-weight:600; color:var(--primary);">₹${fin.profitRangeMin.toLocaleString()} – ₹${fin.profitRangeMax.toLocaleString()}</td>
        <td>${fin.profitMarginMin}%–${fin.profitMarginMax}%</td>
      `;
      body.appendChild(tr);
    });

    if (assumptionsBox) {
      assumptionsBox.innerHTML = `<strong>Regional Baseline Estimate (Unverified):</strong> Computed for <strong>${acres} acre(s)</strong> (${activeSeason}) using baseline agronomic planning cost/yield figures and reference mandi prices. Supply verified DES/ANGRAU figures in <code>data/crop_economics.csv</code> or enter custom Cost/Yield/Price on the left.`;
      assumptionsBox.style.display = "block";
    }

    const best = evals[0];
    if (best) {
      const fin = best.financials;
      const setTxt = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
      setTxt("breakdown-land", `${acres} acres`);
      setTxt("breakdown-season", activeSeason);
      setTxt("breakdown-crop", `${isTe ? translateMandiTerm(best.crop) : best.crop} (Unverified Baseline)`);
      setTxt("breakdown-yield", `${best.yieldRange.expectedYieldMin}–${best.yieldRange.expectedYieldMax} Quintals`);
      setTxt("breakdown-price", `₹${best.mandiPrice.toLocaleString()}/Qtl (Reference)`);
      setTxt("breakdown-cost", `₹${fin.totalCost.toLocaleString()}`);
      setTxt("breakdown-revenue", `₹${fin.revenueMin.toLocaleString()}–₹${fin.revenueMax.toLocaleString()}`);
      setTxt("breakdown-profit", `₹${fin.profitMin.toLocaleString()}–₹${fin.profitMax.toLocaleString()}`);
      setTxt("breakdown-range", `₹${fin.profitRangeMin.toLocaleString()} – ₹${fin.profitRangeMax.toLocaleString()}`);
      setTxt("breakdown-source", "Regional Agronomic Baseline (Unverified Reference)");
    }
  });
}

// ---------- DOCTOR CROP & MULTIMODAL REMEDIES ----------
let doctorRecorder = null;
let doctorChunks = [];
let doctorBlob = null;

const recordSymptomBtn = document.getElementById("recordSymptomBtn");
const stopSymptomBtn = document.getElementById("stopSymptomBtn");
const leafImageInput = document.getElementById("leafImageInput");

recordSymptomBtn.addEventListener("click", async () => {
  doctorChunks = [];
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    doctorRecorder = new MediaRecorder(stream);
    doctorRecorder.ondataavailable = e => doctorChunks.push(e.data);
    doctorRecorder.onstop = () => {
      doctorBlob = new Blob(doctorChunks, { type: "audio/webm" });
      document.getElementById("recordingWave").textContent = "Audio query captured successfully.";
    };
    doctorRecorder.start();
    recordSymptomBtn.disabled = true;
    stopSymptomBtn.disabled = false;
    document.getElementById("recordingWave").style.display = "block";
    document.getElementById("recordingWave").textContent = "Recording symptom description...";
  } catch (err) {
    alert("Microphone capture failed. Please check browser permissions: " + err);
  }
});

stopSymptomBtn.addEventListener("click", () => {
  if (doctorRecorder) {
    doctorRecorder.stop();
  }
  recordSymptomBtn.disabled = false;
  stopSymptomBtn.disabled = true;
});

let leafPreviewObjectUrl = null;
let validatedLeafFile = null;
let activeDoctorRequestId = 0;
let activeDoctorAbortController = null;
let lastDoctorDiagnosis = null;
let doctorCatalogCache = null;

function setDoctorFileFeedback(message, isError = false) {
  const el = document.getElementById("doctorFileFeedback");
  if (!el) return;
  if (!message) {
    el.style.display = "none";
    el.textContent = "";
    el.className = "";
    return;
  }
  el.style.display = "block";
  el.className = isError ? "doctor-feedback-error" : "doctor-feedback-ok";
  el.textContent = message;
}

function resetDoctorDiagnosisToPrompt(promptMsg = null) {
  const resultBox = document.getElementById("diagnosisResultBox");
  const loading = document.getElementById("diagnosisLoading");
  if (loading) loading.style.display = "none";
  lastDoctorDiagnosis = null;
  if (resultBox) {
    const msg = promptMsg || (currentLang === "te"
      ? "దయచేసి రోగ నిర్ధారణ కోసం 'Diagnose Crop Health' క్లిక్ చేయండి."
      : "Leaf image loaded. Click 'Diagnose Crop Health' to run analysis.");
    resultBox.innerHTML = `<div class="empty-state"><i class="fa-solid fa-notes-medical"></i><p>${msg}</p></div>`;
  }
}

async function decodeAndValidateLeafFile(file) {
  const isTe = currentLang === "te";
  if (!file) return { valid: false, error: isTe ? "ఫైల్ ఎంచుకోబడలేదు." : "No file selected." };

  const allowedTypes = new Set(["image/jpeg", "image/jpg", "image/png", "image/webp"]);
  const ext = (file.name.split(".").pop() || "").toLowerCase();
  const allowedExts = new Set(["jpg", "jpeg", "png", "webp"]);
  if ((!allowedTypes.has((file.type || "").toLowerCase())) && !allowedExts.has(ext)) {
    return {
      valid: false,
      error: isTe
        ? `మద్దతు లేని ఫైల్ (${ext || file.type}). దయచేసి JPG, JPEG, PNG లేదా WEBP ఫోటో అప్‌లోడ్ చేయండి.`
        : `Unsupported file type (${ext || file.type || "unknown"}). Please upload a JPG, JPEG, PNG, or WEBP leaf photo.`
    };
  }
  if (file.size <= 0) {
    return { valid: false, error: isTe ? "అప్‌లోడ్ చేసిన ఫైల్ ఖాళీగా ఉంది." : "Uploaded file is empty (0 bytes)." };
  }
  if (file.size > 10 * 1024 * 1024) {
    return {
      valid: false,
      error: isTe ? "ఫోటో పరిమాణం 10 MB కంటే ఎక్కువగా ఉంది." : "Image size exceeds 10 MB limit. Please upload a smaller image."
    };
  }

  let bitmap = null;
  let width = 0;
  let height = 0;
  if (typeof createImageBitmap === "function") {
    try {
      bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
      width = bitmap.width;
      height = bitmap.height;
    } catch (_) {
      bitmap = null;
    }
  }
  if (!bitmap) {
    const tmpUrl = URL.createObjectURL(file);
    try {
      const probe = new Image();
      await new Promise((resolve, reject) => {
        probe.onload = () => resolve();
        probe.onerror = () => reject(new Error("decode_failed"));
        probe.src = tmpUrl;
      });
      width = probe.naturalWidth || 0;
      height = probe.naturalHeight || 0;
    } catch (_) {
      URL.revokeObjectURL(tmpUrl);
      return {
        valid: false,
        error: isTe
          ? "చిత్రాన్ని తెరవలేకపోయాము. ఫైల్ పాడైపోయి ఉండవచ్చు."
          : "Could not decode image file. It may be corrupted or not a valid photo."
      };
    } finally {
      URL.revokeObjectURL(tmpUrl);
    }
  }

  if (Math.min(width, height) < 96) {
    if (bitmap && typeof bitmap.close === "function") bitmap.close();
    return {
      valid: false,
      error: isTe
        ? `చిత్రం రిజల్యూషన్ (${width}x${height}) చాలా చిన్నదిగా ఉంది (కనీసం 96x96 అవసరం).`
        : `Image dimensions (${width}x${height}) are too small. Minimum 96x96 px required.`
    };
  }
  if (bitmap && typeof bitmap.close === "function") bitmap.close();
  return { valid: true, width, height, ext: ext.toUpperCase() || "IMAGE" };
}

leafImageInput.addEventListener("change", async () => {
  const file = leafImageInput.files[0];
  const fileNameEl = document.getElementById("uploadFileName");
  const previewWrap = document.getElementById("leafPreviewWrap");
  const previewImg = document.getElementById("leafPreviewImg");
  const diagBtn = document.getElementById("getDiagnosisBtn");

  activeDoctorRequestId++;
  if (activeDoctorAbortController) {
    try { activeDoctorAbortController.abort(); } catch (_) {}
    activeDoctorAbortController = null;
  }
  validatedLeafFile = null;

  if (leafPreviewObjectUrl) {
    URL.revokeObjectURL(leafPreviewObjectUrl);
    leafPreviewObjectUrl = null;
  }
  if (!file) {
    if (fileNameEl) fileNameEl.textContent = "No file selected";
    if (previewWrap && previewImg) {
      previewImg.removeAttribute("src");
      previewWrap.style.display = "none";
    }
    setDoctorFileFeedback("");
    if (diagBtn) diagBtn.disabled = false;
    resetDoctorDiagnosisToPrompt(currentLang === "te"
      ? "రోగ నిర్ధారణ పొందడానికి వ్యాధి సోకిన ఆకు ఫోటోను అప్‌లోడ్ చేయండి."
      : "Upload an infected leaf photo to trigger the AI doctor diagnosis recommendations.");
    return;
  }

  if (fileNameEl) fileNameEl.textContent = file.name;
  const check = await decodeAndValidateLeafFile(file);
  if (!check.valid) {
    if (previewWrap && previewImg) {
      previewImg.removeAttribute("src");
      previewWrap.style.display = "none";
    }
    setDoctorFileFeedback(check.error, true);
    if (diagBtn) diagBtn.disabled = true;
    resetDoctorDiagnosisToPrompt(check.error);
    return;
  }

  validatedLeafFile = file;
  if (diagBtn) diagBtn.disabled = false;
  if (previewWrap && previewImg) {
    leafPreviewObjectUrl = URL.createObjectURL(file);
    previewImg.src = leafPreviewObjectUrl;
    previewWrap.style.display = "block";
  }
  const sizeKb = Math.max(1, Math.round(file.size / 1024));
  setDoctorFileFeedback(
    currentLang === "te"
      ? `చిత్రం సిద్ధంగా ఉంది: ${check.ext} · ${check.width}x${check.height}px · ${sizeKb} KB`
      : `Valid leaf photo ready: ${check.ext} · ${check.width}×${check.height} px · ${sizeKb} KB`,
    false
  );
  resetDoctorDiagnosisToPrompt();
});

const CROP_DISEASE_DB = {
  0: {
    crop: { en: "Apple", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d" },
    disease: { en: "Apple Scab", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c38\u0c4d\u0c15\u0c3e\u0c2c\u0c4d" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Olive-green to brown velvety spots on leaves, causing puckering and premature leaf drop.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c06\u0c32\u0c3f\u0c35\u0c4d-\u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a \u0c28\u0c41\u0c02\u0c21\u0c3f \u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c30\u0c02\u0c17\u0c41 \u0c35\u0c46\u0c32\u0c4d\u0c35\u0c46\u0c1f\u0c4d \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c3f \u0c30\u0c3e\u0c32\u0c3f\u0c2a\u0c4b\u0c24\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Fungus Venturia inaequalis, active in cool, wet spring weather.", te: "\u0c1a\u0c32\u0c4d\u0c32\u0c28\u0c3f \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c24\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c35\u0c46\u0c02\u0c1a\u0c41\u0c30\u0c3f\u0c2f\u0c3e \u0c07\u0c28\u0c47\u0c15\u0c4d\u0c35\u0c3e\u0c32\u0c3f\u0c38\u0c4d \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Apply copper/sulfur sprays, rake and destroy fallen leaves to reduce spores.", te: "\u0c30\u0c3e\u0c17\u0c3f \u0c32\u0c47\u0c26\u0c3e \u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c36\u0c3f\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30 \u0c38\u0c02\u0c39\u0c3e\u0c30\u0c3f\u0c23\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c30\u0c3e\u0c32\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Apply copper/sulfur sprays, rake and destroy fallen leaves to reduce spores.", te: "\u0c30\u0c3e\u0c17\u0c3f \u0c32\u0c47\u0c26\u0c3e \u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c36\u0c3f\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30 \u0c38\u0c02\u0c39\u0c3e\u0c30\u0c3f\u0c23\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c30\u0c3e\u0c32\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Myclobutanil or Captan at tight cluster stage.", te: "\u0c2e\u0c48\u0c15\u0c4d\u0c32\u0c4b\u0c2c\u0c41\u0c1f\u0c3e\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c15\u0c4d\u0c2f\u0c3e\u0c2a\u0c4d\u0c1f\u0c28\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Plant scab-resistant cultivars and prune trees for better air ventilation.", te: "\u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c28\u0c3f\u0c30\u0c4b\u0c27\u0c15 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c2a\u0c46\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Scab infects apple leaves during wet springs. Early treatment prevents crop loss.", te: "\u0c24\u0c21\u0c3f \u0c35\u0c38\u0c02\u0c24\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c06\u0c15\u0c41\u0c32\u0c15\u0c41 \u0c38\u0c4d\u0c15\u0c3e\u0c2c\u0c4d \u0c38\u0c4b\u0c15\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2e\u0c41\u0c02\u0c26\u0c38\u0c4d\u0c24\u0c41 \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c23 \u0c09\u0c24\u0c4d\u0c24\u0c2e\u0c02." }
  },
  1: {
    crop: { en: "Apple", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d" },
    disease: { en: "Apple Black Rot", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c28\u0c32\u0c4d\u0c32 \u0c15\u0c41\u0c33\u0c4d\u0c33\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Reddish-brown frog-eye leaf spots, black cankers on limbs, and shriveled fruit.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c0e\u0c30\u0c4d\u0c30\u0c1f\u0c3f-\u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c30\u0c02\u0c17\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41, \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c2a\u0c48 \u0c28\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c2a\u0c41\u0c02\u0c21\u0c4d\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c0e\u0c02\u0c21\u0c3f\u0c28 \u0c15\u0c3e\u0c2f\u0c32\u0c41." },
    causes: { en: "Fungus Botryosphaeria obtusa, overwintering in dead wood.", te: "\u0c1a\u0c28\u0c3f\u0c2a\u0c4b\u0c2f\u0c3f\u0c28 \u0c15\u0c30\u0c4d\u0c30\u0c32\u0c32\u0c4b \u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c1c\u0c40\u0c35\u0c3f\u0c02\u0c1a\u0c47 \u0c2c\u0c4b\u0c1f\u0c4d\u0c30\u0c3f\u0c2f\u0c4b\u0c38\u0c4d\u0c2b\u0c47\u0c30\u0c3f\u0c2f\u0c3e \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Prune and destroy infected branches during dormancy. Burn infected leaf waste.", te: "\u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c3f \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Prune and destroy infected branches during dormancy. Burn infected leaf waste.", te: "\u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c3f \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Thiophanate-methyl or Captan from pink stage onwards.", te: "\u0c25\u0c3f\u0c2f\u0c4b\u0c2b\u0c3e\u0c28\u0c47\u0c1f\u0c4d-\u0c2e\u0c3f\u0c25\u0c48\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c15\u0c4d\u0c2f\u0c3e\u0c2a\u0c4d\u0c1f\u0c28\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Remove mummified fruit from trees and control insect damage to prevent entry.", te: "Clean, pruning out dead wood and remove mummified fruit." },
    advisory_text: { en: "Pruning out dead wood is critical to control black rot spores.", te: "\u0c28\u0c32\u0c4d\u0c32 \u0c15\u0c41\u0c33\u0c4d\u0c33\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c23\u0c15\u0c41 \u0c0e\u0c02\u0c21\u0c3f\u0c28 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c24\u0c40\u0c38\u0c3f\u0c35\u0c47\u0c2f\u0c21\u0c02 \u0c1a\u0c3e\u0c32\u0c3e \u0c2e\u0c41\u0c16\u0c4d\u0c2f\u0c02." }
  },
  2: {
    crop: { en: "Apple", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d" },
    disease: { en: "Apple Cedar Apple Rust", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c30\u0c38\u0c4d\u0c1f\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Bright yellow-orange spots on upper leaf surfaces, tube-like projections underneath.", te: "\u0c06\u0c15\u0c41\u0c32 \u0c2a\u0c48\u0c2d\u0c3e\u0c17\u0c02\u0c32\u0c4b \u0c2a\u0c4d\u0c30\u0c15\u0c3e\u0c36\u0c35\u0c02\u0c24\u0c2e\u0c48\u0c28 \u0c2a\u0c38\u0c41\u0c2a\u0c41-\u0c28\u0c3e\u0c30\u0c3f\u0c02\u0c1c \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungus Gymnosporangium juniperi-virginianae requiring juniper hosts.", te: "\u0c1c\u0c42\u0c28\u0c3f\u0c2a\u0c30\u0c4d \u0c1a\u0c46\u0c1f\u0c4d\u0c32 \u0c38\u0c39\u0c3e\u0c2f\u0c02\u0c24\u0c4b \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c1c\u0c3f\u0c2e\u0c4d\u0c28\u0c4b\u0c38\u0c4d\u0c2a\u0c4b\u0c30\u0c3e\u0c02\u0c1c\u0c3f\u0c2f\u0c02 \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Remove nearby juniper trees. Spray copper soap on apple leaves in early spring.", te: "\u0c26\u0c17\u0c4d\u0c17\u0c30\u0c32\u0c4b\u0c28\u0c3f \u0c1c\u0c42\u0c28\u0c3f\u0c2a\u0c30\u0c4d \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f. \u0c30\u0c3e\u0c17\u0c3f \u0c38\u0c4b\u0c2a\u0c4d \u0c26\u0c4d\u0c30\u0c3e\u0c35\u0c23\u0c02 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Remove nearby juniper trees. Spray copper soap on apple leaves in early spring.", te: "\u0c26\u0c17\u0c4d\u0c17\u0c30\u0c32\u0c4b\u0c28\u0c3f \u0c1c\u0c42\u0c28\u0c3f\u0c2a\u0c30\u0c4d \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f. \u0c30\u0c3e\u0c17\u0c3f \u0c38\u0c4b\u0c2a\u0c4d \u0c26\u0c4d\u0c30\u0c3e\u0c35\u0c23\u0c02 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Myclobutanil at bud break and every 10 days.", te: "\u0c2e\u0c48\u0c15\u0c4d\u0c32\u0c4b\u0c2c\u0c41\u0c1f\u0c3e\u0c28\u0c3f\u0c32\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28 \u0c2e\u0c02\u0c26\u0c41\u0c32\u0c28\u0c41 \u0c2e\u0c4a\u0c17\u0c4d\u0c17 \u0c26\u0c36\u0c32\u0c4b \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Grow rust-resistant apple cultivars like Liberty or Redfree.", te: "\u0c30\u0c38\u0c4d\u0c1f\u0c4d \u0c28\u0c3f\u0c30\u0c4b\u0c27\u0c15 \u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c2a\u0c46\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Rust requires two hosts to complete its life cycle. Breaking the chain is effective.", te: "\u0c30\u0c38\u0c4d\u0c1f\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c4d\u0c24\u0c3f\u0c15\u0c3f \u0c30\u0c46\u0c02\u0c21\u0c41 \u0c30\u0c15\u0c3e\u0c32 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c05\u0c35\u0c38\u0c30\u0c02. \u0c17\u0c4a\u0c32\u0c41\u0c38\u0c41\u0c28\u0c41 \u0c24\u0c46\u0c02\u0c1a\u0c21\u0c02 \u0c2e\u0c47\u0c32\u0c41 \u0c1a\u0c47\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f." }
  },
  3: {
    crop: { en: "Apple", te: "\u0c06\u0c2a\u0c3f\u0c32\u0c4d" },
    disease: { en: "Apple Healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Leaves are healthy, green, and showing optimal chlorophyll levels with no infection.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e, \u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c0e\u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c32\u0c15\u0c4d\u0c37\u0c23\u0c3e\u0c32\u0c41 \u0c32\u0c47\u0c35\u0c41." },
    causes: { en: "Optimal environmental and soil nutrient parameters.", te: "\u0c05nu\u0c15\u0c42\u0c32\u0c2e\u0c48\u0c28 \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c38\u0c30\u0c48\u0c28 \u0c2a\u0c4b\u0c37\u0c15\u0c3e\u0c32\u0c41." },
    treatment: { en: "No treatment required. Apply organic compost to maintain vigor.", te: "\u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "No treatment required. Apply organic compost to maintain vigor.", te: "\u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Maintain regular weeding, balanced watering, and soil health monitoring.", te: "\u0c15\u0c4d\u0c30\u0c2e\u0c02 \u0c24\u0c2a\u0c4d\u0c2a\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c15\u0c32\u0c41\u0c2a\u0c41 \u0c24\u0c40\u0c2f\u0c21\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c38\u0c30\u0c48\u0c28 \u0c24\u0c21\u0c3f \u0c05\u0c02\u0c26\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Your apple crop is in excellent health. Continue routine farming operations.", te: "\u0c2e\u0c40 \u0c06\u0c2a\u0c3f\u0c32\u0c4d \u0c2a\u0c02\u0c1f \u0c1a\u0c3e\u0c32\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c38\u0c3e\u0c27\u0c3e\u0c30\u0c23 \u0c2a\u0c26\u0c4d\u0c27\u0c24\u0c41\u0c32\u0c41 \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  4: {
    crop: { en: "Blueberry", te: "\u0c2c\u0c4d\u0c32\u0c42\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40" },
    disease: { en: "Blueberry Healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c2c\u0c4d\u0c32\u0c42\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Leaves are green, vibrant, and showing no signs of fungal or bacterial spots.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c0f \u0c24\u0c46\u0c17\u0c41\u0c33\u0c4d\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Optimal climate conditions and ideal soil pH (4.5-5.2).", te: "\u0c05\u0c28\u0c41\u0c15\u0c42\u0c32\u0c2e\u0c48\u0c28 \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c05\u0c28\u0c41\u0c15\u0c42\u0c32\u0c2e\u0c48\u0c28 \u0c2a\u0c3f\u0c39\u0c46\u0c1a\u0c4d (4.5-5.2)." },
    treatment: { en: "No treatment required. Mulch with pine needles to maintain acidity.", te: "\u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c06\u0c2e\u0c4d\u0c32\u0c24\u0c4d\u0c35\u0c02 \u0c15\u0c4b\u0c38\u0c02 \u0c2a\u0c48\u0c28\u0c4d \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "No treatment required. Mulch with pine needles to maintain acidity.", te: "\u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c06\u0c2e\u0c4d\u0c32\u0c24\u0c4d\u0c35\u0c02 \u0c15\u0c4b\u0c38\u0c02 \u0c2a\u0c48\u0c28\u0c4d \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Test soil pH annually to keep it acidic for blueberries.", te: "\u0c2c\u0c4d\u0c32\u0c42\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40\u0c38\u0c4d \u0c15\u0c4b\u0c38\u0c02 \u0c2a\u0c4d\u0c30\u0c24\u0c3f\u0c38\u0c02\u0c35\u0c24\u0c4d\u0c38\u0c30\u0c02 \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c2a\u0c3f\u0c39\u0c46\u0c1a\u0c4d \u0c2a\u0c30\u0c40\u0c15\u0c4d\u0c37\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Blueberry leaves show good health. Keep soil moist and acidic.", te: "\u0c2a\u0c02\u0c1f \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c24\u0c47\u0c2e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c06\u0c2e\u0c4d\u0c32\u0c24\u0c4d\u0c35\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c15\u0c3e\u0c2a\u0c3e\u0c21\u0c02\u0c21\u0c3f." }
  },
  5: {
    crop: { en: "Cherry", te: "\u0c1a\u0c46\u0c30\u0c4d\u0c30\u0c40" },
    disease: { en: "Cherry Powdery Mildew", te: "\u0c1a\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "White, powdery fungal patches on young leaves, curling and distortion.", te: "\u0c32\u0c47\u0c24 \u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c24\u0c46\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c35\u0c02\u0c1f\u0c3f \u0c2a\u0c4a\u0c30 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02, \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2e\u0c41\u0c21\u0c41\u0c1a\u0c41\u0c15\u0c41\u0c2a\u0c4b\u0c35\u0c21\u0c02." },
    causes: { en: "Fungus Podosphaera clandestina, active in warm, dry days with humid nights.", te: "\u0c2a\u0c17\u0c1f\u0c3f \u0c09\u0c37\u0c4d\u0c23\u0c4b\u0c17\u0c4d\u0c30\u0c24 \u0c0e\u0c15\u0c4d\u0c15\u0c41\u0c35\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c2a\u0c4d\u0c2a\u0c41\u0c21\u0c41 \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c2a\u0c4a\u0c21\u0c4b\u0c38\u0c4d\u0c2b\u0c47\u0c30\u0c3e \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Spray sulfur or Neem oil. Avoid overhead irrigation to dry foliage.", te: "\u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f. \u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c21\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Spray sulfur or Neem oil. Avoid overhead irrigation to dry foliage.", te: "\u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f. \u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c21\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Myclobutanil or Triadimefon at first sign.", te: "\u0c2e\u0c48\u0c15\u0c4d\u0c32\u0c4b\u0c2c\u0c41\u0c1f\u0c3e\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c1f\u0c4d\u0c30\u0c2f\u0c3e\u0c21\u0c3f\u0c2e\u0c46\u0c2b\u0c3e\u0c28\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Prune inside branches to improve air flow and sunlight penetration.", te: "\u0c1a\u0c46\u0c1f\u0c4d\u0c1f\u0c41 \u0c32\u0c4b\u0c2a\u0c32\u0c3f \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c35\u0c32\u0c4d\u0c32 \u0c17\u0c3e\u0c32\u0c3f, \u0c35\u0c46\u0c32\u0c41\u0c24\u0c41\u0c30\u0c41 \u0c2c\u0c3e\u0c17\u0c3e \u0c24\u0c17\u0c41\u0c32\u0c41\u0c24\u0c3e\u0c2f\u0c3f." },
    advisory_text: { en: "Powdery mildew stunts young shoots. Early pruning increases sunlight inside the canopy.", te: "\u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c32\u0c47\u0c24 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c26\u0c46\u0c2c\u0c4d\u0c2c\u0c24\u0c40\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c17\u0c3e\u0c32\u0c3f \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." }
  },
  6: {
    crop: { en: "Cherry", te: "\u0c1a\u0c46\u0c30\u0c4d\u0c30\u0c40" },
    disease: { en: "Cherry Healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c1a\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Clean, green cherry leaves with solid canopy growth and zero mildew signs.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Balanced fertilizing and proper branch pruning.", te: "\u0c38\u0c2e\u0c24\u0c41\u0c32\u0c4d\u0c2f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c2a\u0c41." },
    treatment: { en: "None required. Maintain soil moisture.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c24\u0c47\u0c2e\u0c28\u0c41 \u0c15\u0c3e\u0c2a\u0c3e\u0c21\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Maintain soil moisture.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c24\u0c47\u0c2e\u0c28\u0c41 \u0c15\u0c3e\u0c2a\u0c3e\u0c21\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Prune during winter dormancy to promote healthy growth in spring.", te: "\u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c35\u0c32\u0c4d\u0c32 \u0c35\u0c38\u0c02\u0c24\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2a\u0c46\u0c30\u0c41\u0c17\u0c41\u0c24\u0c3e\u0c2f\u0c3f." },
    advisory_text: { en: "Your cherry tree is healthy. Keep watering during dry summer spells.", te: "\u0c1a\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c2a\u0c02\u0c1f \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c35\u0c47\u0c38\u0c35\u0c3f\u0c32\u0c4b \u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c28\u0c40\u0c30\u0c41 \u0c05\u0c02\u0c26\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  7: {
    crop: { en: "Corn", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28" },
    disease: { en: "Corn Gray Leaf Spot", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28 \u0c06\u0c15\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Long, rectangular gray-to-tan leaf lesions running parallel to veins.", te: "\u0c06\u0c15\u0c41\u0c32 \u0c08\u0c28\u0c46\u0c32 \u0c2a\u0c4a\u0c21\u0c35\u0c41\u0c28\u0c3e \u0c26\u0c40\u0c30\u0c4d\u0c18\u0c1a\u0c24\u0c41\u0c30\u0c38\u0c4d\u0c30\u0c3e\u0c15\u0c3e\u0c30 \u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungus Cercospora zeae-maydis, favored by high humidity and warm air.", te: "\u0c05\u0c27\u0c3f\u0c15 \u0c24\u0c47\u0c2e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c35\u0c47\u0c21\u0c3f \u0c17\u0c3e\u0c32\u0c3f \u0c35\u0c32\u0c4d\u0c32 \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c38\u0c46\u0c30\u0c4d\u0c15\u0c4b\u0c38\u0c4d\u0c2a\u0c4b\u0c30\u0c3e \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Chop and till corn debris, rotate with soybeans next season.", te: "\u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c26\u0c41\u0c28\u0c4d\u0c28\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c35\u0c1a\u0c4d\u0c1a\u0c47 \u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d \u0c2a\u0c02\u0c1f\u0c24\u0c4b \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Chop and till corn debris, rotate with soybeans next season.", te: "\u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c26\u0c41\u0c28\u0c4d\u0c28\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c35\u0c1a\u0c4d\u0c1a\u0c47 \u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d \u0c2a\u0c02\u0c1f\u0c24\u0c4b \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Propiconazole or Azoxystrobin early in the season.", te: "\u0c2a\u0c4d\u0c30\u0c4b\u0c2a\u0c3f\u0c15\u0c4b\u0c28\u0c3e\u0c1c\u0c4b\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c05\u0c1c\u0c4b\u0c15\u0c4d\u0c38\u0c3f\u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c4b\u0c2c\u0c3f\u0c28\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Select corn hybrids with high resistance to Gray Leaf Spot.", te: "\u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c24\u0c1f\u0c4d\u0c1f\u0c41\u0c15\u0c41\u0c28\u0c47 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c0e\u0c02\u0c1a\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Gray leaf spot reduces photosynthetic area. Rotate crops to break spore cycle.", te: "\u0c08 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a\u0c26\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c24\u0c17\u0c4d\u0c17\u0c3f\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2a\u0c02\u0c1f \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c3e\u0c32\u0c3e \u0c05\u0c35\u0c38\u0c30\u0c02." }
  },
  8: {
    crop: { en: "Corn", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28" },
    disease: { en: "Corn Common Rust", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28 \u0c24\u0c41\u0c2a\u0c4d\u0c2a\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Powdery cinnamon-brown pustules on both upper and lower leaf surfaces.", te: "\u0c06\u0c15\u0c41\u0c32 \u0c30\u0c46\u0c02\u0c21\u0c41 \u0c35\u0c48\u0c2a\u0c41\u0c32\u0c3e \u0c26\u0c3e\u0c32\u0c4d\u0c1a\u0c3f\u0c28\u0c1a\u0c46\u0c15\u0c4d\u0c15 \u0c30\u0c02\u0c17\u0c41 \u0c2c\u0c4a\u0c2c\u0c4d\u0c2c\u0c32\u0c41/\u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungus Puccinia sorghi, spores blown in by wind from southern areas.", te: "\u0c17\u0c3e\u0c32\u0c3f \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c2a\u0c4d\u0c2f\u0c42\u0c38\u0c3f\u0c28\u0c3f\u0c2f\u0c3e \u0c38\u0c4b\u0c30\u0c4d\u0c17\u0c3f \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Apply organic sulfur powder. Ensure good plant spacing.", te: "\u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c2a\u0c4a\u0c21\u0c3f\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f. \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32 \u0c2e\u0c27\u0c4d\u0c2f \u0c38\u0c30\u0c48\u0c28 \u0c26\u0c42\u0c30\u0c02 \u0c09\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Apply organic sulfur powder. Ensure good plant spacing.", te: "\u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c2a\u0c4a\u0c21\u0c3f\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f. \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32 \u0c2e\u0c27\u0c4d\u0c2f \u0c38\u0c30\u0c48\u0c28 \u0c26\u0c42\u0c30\u0c02 \u0c09\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Pyraclostrobin or Mancozeb if rust appears early.", te: "\u0c2a\u0c48\u0c30\u0c3e\u0c15\u0c4d\u0c32\u0c4b\u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c4b\u0c2c\u0c3f\u0c28\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c3e\u0c02\u0c15\u0c4b\u0c1c\u0c46\u0c2c\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Plant resistant corn hybrids; plant early to avoid peak spore winds.", te: "\u0c24\u0c41\u0c2a\u0c4d\u0c2a\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c24\u0c1f\u0c4d\u0c1f\u0c41\u0c15\u0c41\u0c28\u0c47 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f, \u0c24\u0c4d\u0c35\u0c30\u0c17\u0c3e \u0c28\u0c3e\u0c1f\u0c21\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Common rust thrives in moist weather. Monitor fields weekly during tasseling.", te: "\u0c24\u0c41\u0c2a\u0c4d\u0c2a\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c24\u0c47\u0c2e\u0c24\u0c4b \u0c15\u0c42\u0c21\u0c3f\u0c28 \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c41\u0c17\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c23 \u0c2e\u0c41\u0c16\u0c4d\u0c2f\u0c02." }
  },
  9: {
    crop: { en: "Corn", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28" },
    disease: { en: "Corn Northern Leaf Blight", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28 \u0c32\u0c40\u0c2b\u0c4d \u0c2c\u0c4d\u0c32\u0c48\u0c1f\u0c4d" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Large, cigar-shaped grayish-green lesions on leaves, starting from lower leaves.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c2a\u0c46\u0c26\u0c4d\u0c26 \u0c38\u0c3f\u0c17\u0c3e\u0c30\u0c4d \u0c06\u0c15\u0c3e\u0c30\u0c2a\u0c41 \u0c2c\u0c42\u0c21\u0c3f\u0c26-\u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungus Exserohilum turcicum, active in cool, wet weather.", te: "\u0c1a\u0c32\u0c4d\u0c32\u0c28\u0c3f, \u0c24\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c0e\u0c15\u0c4d\u0c38\u0c46\u0c30\u0c4b\u0c39\u0c3f\u0c32\u0c2e\u0c4d \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Incorporate deep tillage to bury crop residues, rotate crops.", te: "\u0c2d\u0c42\u0c2e\u0c3f\u0c28\u0c3f \u0c32\u0c4b\u0c24\u0c41\u0c17\u0c3e \u0c26\u0c41\u0c28\u0c4d\u0c28\u0c21\u0c02 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c2d\u0c42\u0c2e\u0c3f\u0c32\u0c4b \u0c15\u0c32\u0c2a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Incorporate deep tillage to bury crop residues, rotate crops.", te: "\u0c2d\u0c42\u0c2e\u0c3f\u0c28\u0c3f \u0c32\u0c4b\u0c24\u0c41\u0c17\u0c3e \u0c26\u0c41\u0c28\u0c4d\u0c28\u0c21\u0c02 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c2d\u0c42\u0c2e\u0c3f\u0c32\u0c4b \u0c15\u0c32\u0c2a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Triazole or Strobilurin fungicides at first sign.", te: "\u0c1f\u0c4d\u0c30\u0c2f\u0c3e\u0c1c\u0c4b\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c4b\u0c2c\u0c3f\u0c32\u0c41\u0c30\u0c3f\u0c28\u0c4d \u0c36\u0c3f\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30 \u0c28\u0c3e\u0c36\u0c3f\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Use resistant hybrid varieties and manage weed hosts around fields.", te: "\u0c28\u0c3f\u0c30\u0c4b\u0c27\u0c15 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c17\u0c1f\u0c4d\u0c32\u0c2a\u0c48 \u0c15\u0c32\u0c41\u0c2a\u0c41 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Northern leaf blight spreads rapidly in wet conditions. Early scouting is key.", te: "Northern leaf blight \u0c24\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c23 \u0c2e\u0c41\u0c16\u0c4d\u0c2f\u0c02." }
  },
  10: {
    crop: { en: "Corn", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28" },
    disease: { en: "Corn Healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c1c\u0c4a\u0c28\u0c4d\u0c28 \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Vibrant, dark green corn leaves with zero lesions, spots or rust pustules.", te: "\u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c32\u0c47\u0c26\u0c3e \u0c24\u0c41\u0c2a\u0c4d\u0c2a\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c2c\u0c32\u0c02\u0c17\u0c3e, \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Adequate nitrogen fertilizer application and dry climate.", te: "\u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c28\u0c24\u0c4d\u0c30\u0c1c\u0c28\u0c3f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c05\u0c02\u0c26\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c05\u0c28\u0c41\u0c15\u0c42\u0c32 \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02." },
    treatment: { en: "None required. Maintain weed control.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c15\u0c32\u0c41\u0c2a\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c38\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Maintain weed control.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c15\u0c32\u0c41\u0c2a\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c38\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Apply balanced N-P-K fertilizer based on soil tests.", te: "\u0c28\u0c47\u0c32 \u0c2a\u0c30\u0c40\u0c15\u0c4d\u0c37\u0c32 \u0c06\u0c27\u0c3e\u0c30\u0c02\u0c17\u0c3e \u0c38\u0c2e\u0c24\u0c41\u0c32\u0c4d\u0c2f \u0c0e\u0c28\u0c4d-\u0c2a\u0c3f-\u0c15\u0c46 \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Your corn crop is in excellent condition. Ensure water availability during tasseling.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c2a\u0c42\u0c24 \u0c26\u0c36\u0c32\u0c4b \u0c28\u0c40\u0c1f\u0c3f \u0c0e\u0c26\u0c4d\u0c26\u0c21\u0c3f \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." }
  },
  11: {
    crop: { en: "Grape", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37" },
    disease: { en: "Grape Black Rot", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37 \u0c28\u0c32\u0c4d\u0c32 \u0c15\u0c41\u0c33\u0c4d\u0c33\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Circular red-brown spots on leaves, shriveled hard black berries resembling mummies.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c17\u0c41\u0c02\u0c21\u0c4d\u0c30\u0c1f\u0c3f \u0c0e\u0c30\u0c4d\u0c30\u0c1f\u0c3f-\u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c15\u0c3e\u0c2f\u0c32\u0c41 \u0c28\u0c32\u0c4d\u0c32\u0c17\u0c3e \u0c0e\u0c02\u0c21\u0c3f\u0c2a\u0c4b\u0c35\u0c21\u0c02." },
    causes: { en: "Fungus Guignardia bidwellii, thriving in warm, humid weather.", te: "\u0c35\u0c47\u0c21\u0c3f, \u0c24\u0c47\u0c2e\u0c24\u0c4b \u0c15\u0c42\u0c21\u0c3f\u0c28 \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c17\u0c3f\u0c17\u0c4d\u0c28\u0c3e\u0c30\u0c4d\u0c21\u0c3f\u0c2f\u0c3e \u0c05\u0c28\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Remove and burn all mummified fruit and infected canes during pruning.", te: "\u0c0e\u0c02\u0c21\u0c3f\u0c28 \u0c15\u0c3e\u0c2f\u0c32\u0c28\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c24\u0c40\u0c17\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c3f \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Remove and burn all mummified fruit and infected canes during pruning.", te: "\u0c0e\u0c02\u0c21\u0c3f\u0c28 \u0c15\u0c3e\u0c2f\u0c32\u0c28\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c24\u0c40\u0c17\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c3f \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Myclobutanil or Mancozeb starting from bud break.", te: "\u0c2e\u0c48\u0c15\u0c4d\u0c32\u0c4b\u0c2c\u0c41\u0c1f\u0c3e\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c3e\u0c02\u0c15\u0c4b\u0c1c\u0c46\u0c2c\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Keep grape vines off the ground, prune lower leaves for ventilation.", te: "\u0c24\u0c40\u0c17\u0c32\u0c28\u0c41 \u0c28\u0c47\u0c32\u0c2a\u0c48 \u0c2a\u0c21\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c2a\u0c48\u0c15\u0c3f \u0c15\u0c1f\u0c4d\u0c1f\u0c02\u0c21\u0c3f, \u0c17\u0c3e\u0c32\u0c3f \u0c15\u0c4b\u0c38\u0c02 \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c24\u0c40\u0c38\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Black rot can destroy the entire harvest. Maintain strict sanitation in the vineyard.", te: "Black rot \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c2e\u0c4a\u0c24\u0c4d\u0c24\u0c02 \u0c2a\u0c02\u0c1f\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2a\u0c30\u0c3f\u0c36\u0c41\u0c2d\u0c4d\u0c30\u0c24 \u0c1a\u0c3e\u0c32\u0c3e \u0c2e\u0c41\u0c16\u0c4d\u0c2f\u0c02." }
  },
  12: {
    crop: { en: "Grape", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37" },
    disease: { en: "Grape Esca_Black_Measles", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37 \u0c0e\u0c38\u0c4d\u0c15\u0c3e \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Tiger-stripe yellowing between veins, dark spots on grape skins.", te: "\u0c06\u0c15\u0c41 \u0c08\u0c28\u0c46\u0c32 \u0c2e\u0c27\u0c4d\u0c2f \u0c1f\u0c48\u0c17\u0c30\u0c4d \u0c17\u0c40\u0c24\u0c32 \u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c30\u0c02\u0c17\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungi Phaeomoniella chlamydospora entering through pruning cuts.", te: "\u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c2a\u0c41 \u0c17\u0c3e\u0c2f\u0c3e\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c2a\u0c4d\u0c30\u0c35\u0c47\u0c36\u0c3f\u0c02\u0c1a\u0c47 \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c3e\u0c32\u0c41." },
    treatment: { en: "Paint pruning cuts with wound sealants. Remove heavily infected vines.", te: "\u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c3f\u0c28 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32 \u0c17\u0c3e\u0c2f\u0c3e\u0c32\u0c15\u0c41 \u0c2a\u0c42\u0c24 \u0c2a\u0c42\u0c2f\u0c02\u0c21\u0c3f. \u0c24\u0c40\u0c35\u0c4d\u0c30\u0c02\u0c17\u0c3e \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c24\u0c40\u0c17\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Paint pruning cuts with wound sealants. Remove heavily infected vines.", te: "\u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c3f\u0c28 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32 \u0c17\u0c3e\u0c2f\u0c3e\u0c32\u0c15\u0c41 \u0c2a\u0c42\u0c24 \u0c2a\u0c42\u0c2f\u0c02\u0c21\u0c3f. \u0c24\u0c40\u0c35\u0c4d\u0c30\u0c02\u0c17\u0c3e \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c24\u0c40\u0c17\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "No chemical cure is highly effective; apply preventative copper paste.", te: "\u0c16\u0c1a\u0c4d\u0c1a\u0c3f\u0c24\u0c2e\u0c48\u0c28 \u0c30\u0c38\u0c3e\u0c2f\u0c28 \u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c32\u0c47\u0c26\u0c41. \u0c30\u0c3e\u0c17\u0c3f \u0c2a\u0c42\u0c24\u0c32\u0c28\u0c41 \u0c2a\u0c42\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Disinfect pruning shears with bleach/alcohol between vines.", te: "\u0c12\u0c15 \u0c24\u0c40\u0c17 \u0c28\u0c41\u0c02\u0c21\u0c3f \u0c2e\u0c30\u0c4b \u0c24\u0c40\u0c17\u0c15\u0c41 \u0c35\u0c46\u0c33\u0c4d\u0c32\u0c47\u0c1f\u0c2a\u0c4d\u0c2a\u0c41\u0c21\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c46\u0c30\u0c32\u0c28\u0c41 \u0c36\u0c41\u0c2d\u0c4d\u0c30\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Esca is a wood-rotting disease. Disinfecting tools prevents spreading spores.", te: "\u0c07\u0c26\u0c3f \u0c1a\u0c46\u0c15\u0c4d\u0c15\u0c28\u0c41 \u0c15\u0c41\u0c33\u0c4d\u0c33\u0c3f\u0c02\u0c2a\u0c1c\u0c47\u0c38\u0c47 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41. \u0c2a\u0c28\u0c3f\u0c2e\u0c41\u0c1f\u0c4d\u0c32 \u0c2a\u0c30\u0c3f\u0c36\u0c41\u0c2d\u0c4d\u0c30\u0c24 \u0c05\u0c35\u0c38\u0c30\u0c02." }
  },
  13: {
    crop: { en: "Grape", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37" },
    disease: { en: "Grape Leaf_blight_Isariopsis_Leaf_Spot", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37 \u0c06\u0c15\u0c41 \u0c2c\u0c4d\u0c32\u0c48\u0c1f\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Dull brown irregular spots on leaves, causing tissue to dry and crumble.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c15\u0c4d\u0c30\u0c2e\u0c30\u0c39\u0c3f\u0c24 \u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c30\u0c02\u0c17\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c0e\u0c02\u0c21\u0c3f\u0c2a\u0c4b\u0c35\u0c21\u0c02." },
    causes: { en: "Fungus Pseudocercospora vitis, spread by splashing water.", te: "\u0c28\u0c40\u0c1f\u0c3f \u0c24\u0c41\u0c02\u0c2a\u0c30\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c38\u0c41\u0c21\u0c4b\u0c38\u0c46\u0c30\u0c4d\u0c15\u0c4b\u0c38\u0c4d\u0c2a\u0c4b\u0c30\u0c3e \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Rake and destroy fallen leaves. Water vines at the base, not overhead.", te: "Rake \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c30\u0c3e\u0c32\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f. \u0c2e\u0c4a\u0c26\u0c1f\u0c4d\u0c32\u0c4b\u0c28\u0c47 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c4b\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Rake and destroy fallen leaves. Water vines at the base, not overhead.", te: "Rake \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c30\u0c3e\u0c32\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f. \u0c2e\u0c4a\u0c26\u0c1f\u0c4d\u0c32\u0c4b\u0c28\u0c47 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c4b\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Copper hydroxide or Bordeaux mixture.", te: "\u0c30\u0c3e\u0c17\u0c3f \u0c39\u0c48\u0c21\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c38\u0c48\u0c21\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2c\u0c4b\u0c30\u0c4d\u0c21\u0c4b \u0c2e\u0c3f\u0c36\u0c4d\u0c30\u0c2e\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Ensure proper vine spacing and row orientation to catch morning sun.", te: "\u0c24\u0c40\u0c17\u0c32\u0c15\u0c41 \u0c09\u0c26\u0c2f\u0c02 \u0c0e\u0c02\u0c21 \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c38\u0c30\u0c48\u0c28 \u0c26\u0c3f\u0c36\u0c32\u0c4b \u0c28\u0c3e\u0c1f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Leaf blight weakens vine photosynthesis. Prune lower shoots to increase airflow.", te: "\u0c06\u0c15\u0c41 \u0c2c\u0c4d\u0c32\u0c48\u0c1f\u0c4d \u0c15\u0c3f\u0c30\u0c23\u0c1c\u0c28\u0c4d\u0c2f \u0c38\u0c02\u0c2f\u0c4b\u0c17 \u0c15\u0c4d\u0c30\u0c3f\u0c2f\u0c28\u0c41 \u0c24\u0c17\u0c4d\u0c17\u0c3f\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c17\u0c3e\u0c32\u0c3f \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  14: {
    crop: { en: "Grape", te: "\u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37" },
    disease: { en: "Grape Healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c26\u0c4d\u0c30\u0c3e\u0c15\u0c4d\u0c37 \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Vigorous green grape leaves, healthy tendrils, and clean developing berries.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41, \u0c24\u0c40\u0c17\u0c32\u0c41 \u0c0e\u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c24\u0c46\u0c17\u0c41\u0c33\u0c4d\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Good canopy management and soil drainage.", te: "\u0c2e\u0c02\u0c1a\u0c3f \u0c24\u0c40\u0c17\u0c32 \u0c2a\u0c46\u0c02\u0c2a\u0c15\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c28\u0c40\u0c1f\u0c3f \u0c2a\u0c3e\u0c30\u0c41\u0c26\u0c32." },
    treatment: { en: "None required. Maintain soil moisture levels.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c28\u0c47\u0c32\u0c32\u0c4b \u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c24\u0c47\u0c2e \u0c09\u0c02\u0c21\u0c47\u0c32\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Maintain soil moisture levels.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c28\u0c47\u0c32\u0c32\u0c4b \u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c24\u0c47\u0c2e \u0c09\u0c02\u0c21\u0c47\u0c32\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Apply organic compost around vine bases in spring.", te: "\u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Vines are in excellent condition. Ensure training wires support the weight.", te: "\u0c24\u0c40\u0c17\u0c32\u0c41 \u0c2c\u0c32\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c2a\u0c02\u0c26\u0c3f\u0c30\u0c3f \u0c38\u0c30\u0c3f\u0c17\u0c4d\u0c17\u0c3e \u0c09\u0c02\u0c21\u0c47\u0c32\u0c3e \u0c1a\u0c42\u0c38\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." }
  },
  15: {
    crop: { en: "Orange", te: "\u0c28\u0c3e\u0c30\u0c3f\u0c02\u0c1c" },
    disease: { en: "Orange___Haunglongbing_Citrus_greening", te: "\u0c28\u0c3e\u0c30\u0c3f\u0c02\u0c1c \u0c17\u0c4d\u0c30\u0c40\u0c28\u0c3f\u0c02\u0c17\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Mottled yellow leaves, stunted twig growth, and bitter lopsided green fruits.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c30\u0c02\u0c17\u0c41\u0c32\u0c4b\u0c15\u0c3f \u0c2e\u0c3e\u0c30\u0c21\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c1a\u0c47\u0c26\u0c41 \u0c17\u0c41\u0c02\u0c21\u0c4d\u0c30\u0c02\u0c17\u0c3e \u0c32\u0c47\u0c28\u0c3f \u0c15\u0c3e\u0c2f\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Bacteria Candidatus Liberibacter asiaticus, spread by Asian Citrus Psyllid vector.", te: "\u0c38\u0c3f\u0c1f\u0c4d\u0c30\u0c38\u0c4d \u0c38\u0c3f\u0c32\u0c4d\u0c32\u0c3e \u0c15\u0c40\u0c1f\u0c15\u0c02 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c2c\u0c4d\u0c2f\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c3e." },
    treatment: { en: "No cure. Promptly remove and burn infected trees to protect orchards.", te: "\u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c3f\u0c17\u0c24\u0c3e \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c15\u0c3e\u0c2a\u0c3e\u0c21\u0c1f\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "No cure. Promptly remove and burn infected trees to protect orchards.", te: "\u0c1a\u0c3f\u0c15\u0c3f\u0c24\u0c4d\u0c38 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c3f\u0c17\u0c24\u0c3e \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c15\u0c3e\u0c2a\u0c3e\u0c21\u0c1f\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Control psyllid vectors with Imidacloprid or Thiamethoxam.", te: "\u0c15\u0c40\u0c1f\u0c15\u0c3e\u0c32 \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c23\u0c15\u0c41 \u0c07\u0c2e\u0c3f\u0c21\u0c3e\u0c15\u0c4d\u0c32\u0c4b\u0c2a\u0c4d\u0c30\u0c3f\u0c21\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c25\u0c2f\u0c3e\u0c2e\u0c46\u0c25\u0c3e\u0c15\u0c4d\u0c38\u0c3e\u0c2e\u0c4d \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Use certified disease-free grafted trees and monitor for psyllid vectors.", te: "\u0c27\u0c43\u0c35\u0c40\u0c15\u0c30\u0c3f\u0c02\u0c1a\u0c2c\u0c21\u0c3f\u0c28 \u0c28\u0c3e\u0c23\u0c4d\u0c2f\u0c2e\u0c48\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c1f\u0c02\u0c21\u0c3f, \u0c15\u0c40\u0c1f\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Citrus greening is fatal. Early eradication of infected trees prevents orchard collapse.", te: "Citrus greening \u0c05\u0c24\u0c4d\u0c2f\u0c02\u0c24 \u0c39\u0c3e\u0c28\u0c3f\u0c15\u0c30\u0c02. \u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c1a\u0c46\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c05\u0c35\u0c38\u0c30\u0c02." }
  },
  16: {
    crop: { en: "Peach", te: "\u0c2a\u0c40\u0c1a\u0c4d" },
    disease: { en: "Peach___Bacterial_spot", te: "\u0c2a\u0c40\u0c1a\u0c4d \u0c2c\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c32\u0c4d \u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Water-soaked lesions on leaf undersides, turning brown and falling out (shot-holes).", te: "\u0c06\u0c15\u0c41\u0c32 \u0c35\u0c46\u0c28\u0c41\u0c15 \u0c28\u0c40\u0c1f\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c3f \u0c30\u0c02\u0c27\u0c4d\u0c30\u0c3e\u0c32\u0c41 (\u0c37\u0c3e\u0c1f\u0c4d-\u0c39\u0c4b\u0c32\u0c4d\u0c38\u0c4d) \u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Bacteria Xanthomonas campestris pv. pruni, entering through stomata.", te: "\u0c06\u0c15\u0c41 \u0c30\u0c02\u0c27\u0c4d\u0c30\u0c3e\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c2a\u0c4d\u0c30\u0c35\u0c47\u0c36\u0c3f\u0c02\u0c1a\u0c47 \u0c36\u0c3e\u0c02\u0c24\u0c4b\u0c2e\u0c4b\u0c28\u0c3e\u0c38\u0c4d \u0c05\u0c28\u0c47 \u0c2c\u0c4d\u0c2f\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c3e." },
    treatment: { en: "Apply copper sprays in autumn and late winter dormancy.", te: "\u0c36\u0c30\u0c26\u0c43\u0c24\u0c41\u0c35\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c30\u0c3e\u0c17\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40\u0c32\u0c41 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Apply copper sprays in autumn and late winter dormancy.", te: "\u0c36\u0c30\u0c26\u0c43\u0c24\u0c41\u0c35\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c30\u0c3e\u0c17\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40\u0c32\u0c41 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Oxytetracycline during the growing season.", te: "\u0c2a\u0c02\u0c1f \u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c06\u0c15\u0c4d\u0c38\u0c3f\u0c1f\u0c46\u0c1f\u0c4d\u0c30\u0c3e\u0c38\u0c48\u0c15\u0c4d\u0c32\u0c3f\u0c28\u0c4d \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Avoid planting peach trees in sandy soils, which predisposes plants.", te: "\u0c07\u0c38\u0c41\u0c15 \u0c28\u0c47\u0c32\u0c32\u0c4d\u0c32\u0c4b \u0c28\u0c3e\u0c1f\u0c21\u0c02 \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Bacterial spot defoliates trees. Avoid overhead nitrogen sprays which soften tissue.", te: "\u0c07\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c30\u0c3e\u0c32\u0c4d\u0c1a\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c05\u0c27\u0c3f\u0c15 \u0c28\u0c24\u0c4d\u0c30\u0c1c\u0c28\u0c3f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32 \u0c35\u0c3e\u0c21\u0c15\u0c02 \u0c24\u0c17\u0c4d\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  17: {
    crop: { en: "Peach", te: "\u0c2a\u0c40\u0c1a\u0c4d" },
    disease: { en: "Peach___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c2a\u0c40\u0c1a\u0c4d \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Lush, healthy green peach leaves with zero shot-holes or bacterial spots.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c30\u0c02\u0c27\u0c4d\u0c30\u0c3e\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Good air movement and adequate trace elements.", te: "\u0c2e\u0c02\u0c1a\u0c3f \u0c17\u0c3e\u0c32\u0c3f \u0c2a\u0c4d\u0c30\u0c38\u0c30\u0c23 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c38\u0c42\u0c15\u0c4d\u0c37\u0c4d\u0c2e\u0c2a\u0c4b\u0c37\u0c15\u0c3e\u0c32\u0c41." },
    treatment: { en: "None required. Irrigate base of trees.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c1a\u0c46\u0c1f\u0c4d\u0c32 \u0c2e\u0c4a\u0c26\u0c1f\u0c4d\u0c32\u0c4b\u0c28\u0c47 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c4b\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Irrigate base of trees.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c1a\u0c46\u0c1f\u0c4d\u0c32 \u0c2e\u0c4a\u0c26\u0c1f\u0c4d\u0c32\u0c4b\u0c28\u0c47 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c4b\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Apply mulch around tree driplines to retain moisture.", te: "\u0c24\u0c47\u0c2e \u0c15\u0c4b\u0c38\u0c02 \u0c1a\u0c46\u0c1f\u0c4d\u0c32 \u0c1a\u0c41\u0c1f\u0c4d\u0c1f\u0c42 \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Peach tree shows great vigor. Keep monitoring for boring insects.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15 \u0c2c\u0c32\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c15\u0c3e\u0c02\u0c21\u0c02 \u0c24\u0c4a\u0c32\u0c3f\u0c1a\u0c47 \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  18: {
    crop: { en: "Pepper_bell", te: "\u0c2c\u0c46\u0c32\u0c4d \u0c2a\u0c46\u0c2a\u0c4d\u0c2a\u0c30\u0c4d" },
    disease: { en: "Pepper_bell___Bacterial_spot", te: "\u0c2e\u0c3f\u0c30\u0c2a \u0c2c\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c32\u0c4d \u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Small, circular spots on leaves that turn brown, causing leaf yellowing and drop.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c1a\u0c3f\u0c28\u0c4d\u0c28 \u0c17\u0c41\u0c02\u0c21\u0c4d\u0c30\u0c1f\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c3f \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c30\u0c02\u0c17\u0c41\u0c32\u0c4b\u0c15\u0c3f \u0c2e\u0c3e\u0c30\u0c3f \u0c30\u0c3e\u0c32\u0c3f\u0c2a\u0c4b\u0c24\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Bacteria Xanthomonas campestris pv. vesicatoria, seed-borne.", te: "\u0c35\u0c3f\u0c24\u0c4d\u0c24\u0c28\u0c3e\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c36\u0c3e\u0c02\u0c24\u0c4b\u0c2e\u0c4b\u0c28\u0c3e\u0c38\u0c4d \u0c2c\u0c4d\u0c2f\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c3e." },
    treatment: { en: "Destroy infected crop residues, use crop rotation for 2 years.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, 2 \u0c0f\u0c33\u0c4d\u0c32\u0c41 \u0c2a\u0c02\u0c1f \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Destroy infected crop residues, use crop rotation for 2 years.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, 2 \u0c0f\u0c33\u0c4d\u0c32\u0c41 \u0c2a\u0c02\u0c1f \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply copper-based fungicides at 7-day intervals.", te: "\u0c30\u0c3e\u0c17\u0c3f \u0c06\u0c27\u0c3e\u0c30\u0c3f\u0c24 \u0c36\u0c3f\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30 \u0c28\u0c3e\u0c36\u0c3f\u0c28\u0c3f \u0c2a\u0c4d\u0c30\u0c24\u0c3f 7 \u0c30\u0c4b\u0c1c\u0c41\u0c32\u0c15\u0c41 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Use certified disease-free seeds and avoid working in wet fields.", te: "\u0c27\u0c43\u0c35\u0c40\u0c15\u0c30\u0c3f\u0c02\u0c1a\u0c2c\u0c21\u0c3f\u0c28 \u0c35\u0c3f\u0c24\u0c4d\u0c24\u0c28\u0c3e\u0c32\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f, \u0c24\u0c21\u0c3f \u0c2a\u0c4a\u0c32\u0c02\u0c32\u0c4b \u0c2a\u0c28\u0c41\u0c32\u0c41 \u0c1a\u0c47\u0c2f\u0c35\u0c26\u0c4d\u0c26\u0c41." },
    advisory_text: { en: "Bacterial spot spreads in warm, wet weather. Avoid overhead irrigation.", te: "\u0c08 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c24\u0c21\u0c3f \u0c35\u0c47\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c41\u0c17\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c1a\u0c3f\u0c32\u0c15\u0c30\u0c3f\u0c02\u0c2a\u0c41 \u0c38\u0c47\u0c26\u0c4d\u0c2f\u0c02 \u0c35\u0c26\u0c4d\u0c26\u0c41." }
  },
  19: {
    crop: { en: "Pepper_bell", te: "\u0c2c\u0c46\u0c32\u0c4d \u0c2a\u0c46\u0c2a\u0c4d\u0c2a\u0c30\u0c4d" },
    disease: { en: "Pepper_bell___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c2e\u0c3f\u0c30\u0c2a \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Thick, shiny green pepper leaves showing optimal growth and no spots.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2e\u0c02\u0c26\u0c02\u0c17\u0c3e, \u0c2e\u0c46\u0c30\u0c41\u0c38\u0c4d\u0c24\u0c42 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Good soil organic matter and balanced potassium nutrients.", te: "\u0c28\u0c47\u0c32\u0c32\u0c4b \u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c15\u0c30\u0c4d\u0c2c\u0c28\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c4a\u0c1f\u0c3e\u0c37\u0c3f\u0c2f\u0c02 \u0c2a\u0c4b\u0c37\u0c15\u0c3e\u0c32\u0c41 \u0c38\u0c30\u0c3f\u0c17\u0c4d\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    treatment: { en: "None required. Ensure staking support.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c4a\u0c15\u0c4d\u0c15 \u0c28\u0c3f\u0c32\u0c2c\u0c21\u0c1f\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c38\u0c2a\u0c4b\u0c30\u0c4d\u0c1f\u0c4d \u0c07\u0c35\u0c4d\u0c35\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Ensure staking support.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c4a\u0c15\u0c4d\u0c15 \u0c28\u0c3f\u0c32\u0c2c\u0c21\u0c1f\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c38\u0c2a\u0c4b\u0c30\u0c4d\u0c1f\u0c4d \u0c07\u0c35\u0c4d\u0c35\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Maintain uniform watering to prevent blossom end rot.", te: "\u0c15\u0c3e\u0c2f\u0c32\u0c41 \u0c15\u0c41\u0c33\u0c4d\u0c33\u0c3f\u0c2a\u0c4b\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c09\u0c02\u0c21\u0c1f\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c38\u0c2e\u0c3e\u0c28\u0c02\u0c17\u0c3e \u0c28\u0c40\u0c30\u0c41 \u0c05\u0c02\u0c26\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Your pepper plants are healthy. Watch for aphids on new growth.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c2a\u0c47\u0c28\u0c41\u0c2c\u0c02\u0c15 \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  20: {
    crop: { en: "Potato", te: "\u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a" },
    disease: { en: "Potato___Early_blight", te: "\u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a \u0c06\u0c15\u0c41 \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Dark, concentric ring spots (target-board pattern) on older lower leaves.", te: "\u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c2e\u0c41\u0c26\u0c3f\u0c30\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c17\u0c41\u0c02\u0c21\u0c4d\u0c30\u0c1f\u0c3f \u0c35\u0c32\u0c2f\u0c3e\u0c32 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 (\u0c1f\u0c3e\u0c30\u0c4d\u0c17\u0c46\u0c1f\u0c4d \u0c2c\u0c4b\u0c30\u0c4d\u0c21\u0c4d) \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungus Alternaria solani, infecting stressed plants.", te: "\u0c2c\u0c32\u0c39\u0c40\u0c28\u0c2e\u0c48\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c15\u0c41 \u0c38\u0c4b\u0c15\u0c47 \u0c06\u0c32\u0c4d\u0c1f\u0c30\u0c4d\u0c28\u0c47\u0c30\u0c3f\u0c2f\u0c3e \u0c38\u0c4b\u0c32\u0c3e\u0c28\u0c3f \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Apply compost tea, prune lower leaves, and maintain plant vigor.", te: "\u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c15\u0c37\u0c3e\u0c2f\u0c3e\u0c32\u0c41 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f, \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Apply compost tea, prune lower leaves, and maintain plant vigor.", te: "\u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c15\u0c37\u0c3e\u0c2f\u0c3e\u0c32\u0c41 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f, \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Chlorothalonil or Mancozeb.", te: "\u0c15\u0c4d\u0c32\u0c4b\u0c30\u0c4b\u0c25\u0c32\u0c4b\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c3e\u0c02\u0c15\u0c4b\u0c1c\u0c46\u0c2c\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Rotate crops with non-solanaceous crops, avoid overhead watering.", te: "\u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a \u0c32\u0c47\u0c28\u0c3f \u0c2a\u0c02\u0c1f\u0c32\u0c24\u0c4b \u0c2a\u0c02\u0c1f \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Early blight spreads on older leaves first. Remove lower leaves to limit soil contact.", te: "\u0c08 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32 \u0c28\u0c41\u0c02\u0c21\u0c3f \u0c2a\u0c4d\u0c30\u0c3e\u0c30\u0c02\u0c2d\u0c2e\u0c35\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c35\u0c3e\u0c1f\u0c3f\u0c28\u0c3f \u0c24\u0c40\u0c38\u0c3f\u0c35\u0c47\u0c2f\u0c21\u0c02 \u0c2e\u0c02\u0c1a\u0c3f\u0c26\u0c3f." }
  },
  21: {
    crop: { en: "Potato", te: "\u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a" },
    disease: { en: "Potato___Late_blight", te: "\u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a \u0c2c\u0c4d\u0c32\u0c48\u0c1f\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Large, dark water-soaked lesions with white mold fuzzy growth on leaf edges.", te: "\u0c06\u0c15\u0c41\u0c32 \u0c05\u0c02\u0c1a\u0c41\u0c32\u0c32\u0c4b \u0c2a\u0c46\u0c26\u0c4d\u0c26 \u0c28\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c24\u0c21\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c24\u0c46\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c2c\u0c42\u0c1c\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Oomycete Phytophthora infestans, spreading rapidly in cool, wet weather.", te: "\u0c1a\u0c32\u0c4d\u0c32\u0c28\u0c3f, \u0c24\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c35\u0c47\u0c17\u0c02\u0c17\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c2b\u0c48\u0c1f\u0c4b\u0c2b\u0c4d\u0c24\u0c4b\u0c30\u0c3e \u0c07\u0c28\u0c4d\u0c2b\u0c46\u0c38\u0c4d\u0c1f\u0c3e\u0c28\u0c4d\u0c38\u0c4d." },
    treatment: { en: "Destroy infected potato plants immediately. Burn or bury them deep.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c35\u0c46\u0c02\u0c1f\u0c28\u0c47 \u0c2a\u0c40\u0c15\u0c47\u0c38\u0c3f \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c02\u0c21\u0c3f \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f\u0c32\u0c4b \u0c2a\u0c42\u0c21\u0c4d\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Destroy infected potato plants immediately. Burn or bury them deep.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c35\u0c46\u0c02\u0c1f\u0c28\u0c47 \u0c2a\u0c40\u0c15\u0c47\u0c38\u0c3f \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c02\u0c21\u0c3f \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f\u0c32\u0c4b \u0c2a\u0c42\u0c21\u0c4d\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Metalaxyl or Chlorothalonil preventatively.", te: "\u0c2e\u0c46\u0c1f\u0c3e\u0c32\u0c3e\u0c15\u0c4d\u0c38\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c15\u0c4d\u0c32\u0c4b\u0c30\u0c4b\u0c25\u0c32\u0c4b\u0c28\u0c3f\u0c32\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2e\u0c41\u0c02\u0c26\u0c38\u0c4d\u0c24\u0c41\u0c17\u0c3e \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Plant certified disease-free seed tubers, avoid late watering.", te: "\u0c28\u0c3e\u0c23\u0c4d\u0c2f\u0c2e\u0c48\u0c28 \u0c35\u0c3f\u0c24\u0c4d\u0c24\u0c28 \u0c26\u0c41\u0c02\u0c2a\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f, \u0c38\u0c3e\u0c2f\u0c02\u0c24\u0c4d\u0c30\u0c02 \u0c35\u0c47\u0c33\u0c32\u0c4d\u0c32\u0c4b \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c46\u0c1f\u0c4d\u0c1f\u0c35\u0c26\u0c4d\u0c26\u0c41." },
    advisory_text: { en: "Late blight can destroy fields in days. Remove all volunteer potatoes.", te: "Late blight \u0c15\u0c4a\u0c26\u0c4d\u0c26\u0c3f \u0c30\u0c4b\u0c1c\u0c41\u0c32\u0c4d\u0c32\u0c4b\u0c28\u0c47 \u0c2a\u0c02\u0c1f\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c23 \u0c05\u0c35\u0c38\u0c30\u0c02." }
  },
  22: {
    crop: { en: "Potato", te: "\u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a" },
    disease: { en: "Potato___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Vibrant green, bushy potato leaves with no early or late blight spots.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2c\u0c02\u0c17\u0c3e\u0c33\u0c3e\u0c26\u0c41\u0c02\u0c2a \u0c2c\u0c4d\u0c32\u0c48\u0c1f\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c33\u0c4d\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Healthy seed tubers and clean soil conditions.", te: "\u0c28\u0c3e\u0c23\u0c4d\u0c2f\u0c2e\u0c48\u0c28 \u0c35\u0c3f\u0c24\u0c4d\u0c24\u0c28 \u0c26\u0c41\u0c02\u0c2a\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c38\u0c4d\u0c35\u0c1a\u0c4d\u0c1b\u0c2e\u0c48\u0c28 \u0c28\u0c47\u0c32." },
    treatment: { en: "None required. Maintain hilling.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f\u0c28\u0c3f \u0c24\u0c4b\u0c2f\u0c21\u0c02 \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Maintain hilling.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f\u0c28\u0c3f \u0c24\u0c4b\u0c2f\u0c21\u0c02 \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Keep rows clear of weeds and monitor for Colorado potato beetle.", te: "\u0c15\u0c32\u0c41\u0c2a\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c38\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c30\u0c4d\u0c2f\u0c35\u0c47\u0c15\u0c4d\u0c37\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Potato crop is in optimal health. Ensure proper soil hilling.", te: "\u0c2a\u0c02\u0c1f \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c26\u0c41\u0c02\u0c2a\u0c32 \u0c1a\u0c41\u0c1f\u0c4d\u0c1f\u0c42 \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f\u0c28\u0c3f \u0c15\u0c2a\u0c4d\u0c2a\u0c02\u0c21\u0c3f." }
  },
  23: {
    crop: { en: "Raspberry", te: "\u0c30\u0c3e\u0c38\u0c4d\u0c2a\u0c4d\u200c\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40" },
    disease: { en: "Raspberry___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c30\u0c3e\u0c38\u0c4d\u0c2a\u0c4d\u200c\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Clean, serrated green raspberry leaves showing zero rust or spot marks.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c0e\u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Good sun exposure and well-draining acidic soil.", te: "\u0c2e\u0c02\u0c1a\u0c3f \u0c0e\u0c02\u0c21 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c28\u0c40\u0c30\u0c41 \u0c07\u0c02\u0c15\u0c47 \u0c06\u0c2e\u0c4d\u0c32 \u0c28\u0c47\u0c32\u0c32\u0c41." },
    treatment: { en: "None required. Keep mulched.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Keep mulched.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Provide trellis support and prune old canes after fruiting.", te: "\u0c24\u0c40\u0c17\u0c32\u0c15\u0c41 \u0c38\u0c2a\u0c4b\u0c30\u0c4d\u0c1f\u0c4d \u0c07\u0c35\u0c4d\u0c35\u0c02\u0c21\u0c3f, \u0c15\u0c3e\u0c2a\u0c41 \u0c2a\u0c42\u0c30\u0c4d\u0c24\u0c2f\u0c4d\u0c2f\u0c3e\u0c15 \u0c2a\u0c3e\u0c24 \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Raspberry foliage looks healthy. Ensure good soil organic matter.", te: "\u0c2a\u0c02\u0c1f \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c28\u0c47\u0c32\u0c32\u0c4b \u0c38\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c40\u0c2f \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41 \u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." }
  },
  24: {
    crop: { en: "Soybean", te: "\u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d" },
    disease: { en: "Soybean___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Trifoliate green soybean leaves showing clean growth with no rust or mildew.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c24\u0c41\u0c2a\u0c4d\u0c2a\u0c41 \u0c32\u0c47\u0c26\u0c3e \u0c24\u0c46\u0c17\u0c41\u0c33\u0c4d\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Good soil drainage and proper seed inoculation.", te: "\u0c2e\u0c02\u0c1a\u0c3f \u0c28\u0c40\u0c1f\u0c3f \u0c2a\u0c3e\u0c30\u0c41\u0c26\u0c32 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c38\u0c30\u0c48\u0c28 \u0c35\u0c3f\u0c24\u0c4d\u0c24\u0c28 \u0c36\u0c41\u0c26\u0c4d\u0c27\u0c3f." },
    treatment: { en: "None required. Monitor weeds.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c15\u0c32\u0c41\u0c2a\u0c41\u0c28\u0c41 \u0c17\u0c2e\u0c28\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Monitor weeds.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c15\u0c32\u0c41\u0c2a\u0c41\u0c28\u0c41 \u0c17\u0c2e\u0c28\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Maintain weed control to avoid nutrient competition.", te: "\u0c2a\u0c4b\u0c37\u0c15\u0c3e\u0c32 \u0c2a\u0c4b\u0c1f\u0c40 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c15\u0c32\u0c41\u0c2a\u0c41\u0c28\u0c41 \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Soybeans are healthy. Monitor for leaf-eating caterpillars.", te: "\u0c38\u0c4b\u0c2f\u0c3e\u0c2c\u0c40\u0c28\u0c4d \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c02\u0c26\u0c3f. \u0c06\u0c15\u0c41\u0c24\u0c3f\u0c28\u0c47 \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c17\u0c2e\u0c28\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  25: {
    crop: { en: "Squash", te: "\u0c38\u0c4d\u0c15\u0c4d\u0c35\u0c3e\u0c37\u0c4d" },
    disease: { en: "Squash___Powdery_mildew", te: "\u0c38\u0c4d\u0c15\u0c4d\u0c35\u0c3e\u0c37\u0c4d \u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "White, talcum-powder-like spots spreading over leaf surfaces and stems.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c15\u0c3e\u0c02\u0c21\u0c02\u0c2a\u0c48 \u0c24\u0c46\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c2c\u0c42\u0c21\u0c3f\u0c26/\u0c2a\u0c3f\u0c02\u0c21\u0c3f \u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c21\u0c02." },
    causes: { en: "Fungus Podosphaera xanthii, thriving in high humidity.", te: "\u0c05\u0c27\u0c3f\u0c15 \u0c24\u0c47\u0c2e \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c2a\u0c4a\u0c21\u0c4b\u0c38\u0c4d\u0c2b\u0c47\u0c30\u0c3e \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Spray milk-water mix (1:9) or neem oil. Space squash to allow sun.", te: "\u0c2a\u0c3e\u0c32\u0c41-\u0c28\u0c40\u0c30\u0c41 (1:9) \u0c32\u0c47\u0c26\u0c3e \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f, \u0c0e\u0c02\u0c21 \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c1f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Spray milk-water mix (1:9) or neem oil. Space squash to allow sun.", te: "\u0c2a\u0c3e\u0c32\u0c41-\u0c28\u0c40\u0c30\u0c41 (1:9) \u0c32\u0c47\u0c26\u0c3e \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f, \u0c0e\u0c02\u0c21 \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c1f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Myclobutanil or Potassium bicarbonate.", te: "\u0c2e\u0c48\u0c15\u0c4d\u0c32\u0c4b\u0c2c\u0c41\u0c1f\u0c3e\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2a\u0c4a\u0c1f\u0c3e\u0c37\u0c3f\u0c2f\u0c02 \u0c2c\u0c48\u0c15\u0c3e\u0c30\u0c4d\u0c2c\u0c4b\u0c28\u0c47\u0c1f\u0c4d \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Grow powdery-mildew resistant squash varieties, clean tools.", te: "\u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c24\u0c1f\u0c4d\u0c1f\u0c41\u0c15\u0c41\u0c28\u0c47 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c2a\u0c46\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c2a\u0c28\u0c3f\u0c2e\u0c41\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c36\u0c41\u0c2d\u0c4d\u0c30\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Powdery mildew limits squash yield. Early spraying stops the white coating.", te: "\u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c26\u0c3f\u0c17\u0c41\u0c2c\u0c21\u0c3f\u0c28\u0c3f \u0c24\u0c17\u0c4d\u0c17\u0c3f\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c2e\u0c41\u0c02\u0c26\u0c38\u0c4d\u0c24\u0c41 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02." }
  },
  26: {
    crop: { en: "Strawberry", te: "\u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c3e\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40" },
    disease: { en: "Strawberry___Leaf_scorch", te: "\u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c3e\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c32\u0c40\u0c2b\u0c4d \u0c38\u0c4d\u0c15\u0c4b\u0c30\u0c4d\u0c1a\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Dark purple spots on leaves that enlarge and turn dark brown, drying leaves.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c0a\u0c26\u0c3e \u0c30\u0c02\u0c17\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c3f \u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c30\u0c02\u0c17\u0c41\u0c32\u0c4b\u0c15\u0c3f \u0c2e\u0c3e\u0c30\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c0e\u0c02\u0c21\u0c3f\u0c2a\u0c4b\u0c35\u0c21\u0c02." },
    causes: { en: "Fungus Diplocarpon earlianum, spreading by water splashes.", te: "\u0c28\u0c40\u0c1f\u0c3f \u0c24\u0c41\u0c02\u0c2a\u0c30\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c21\u0c3f\u0c2a\u0c4d\u0c32\u0c4b\u0c15\u0c3e\u0c30\u0c4d\u0c2a\u0c3e\u0c28\u0c4d \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Remove infected leaves, mulch with straw to prevent soil splash.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c17\u0c21\u0c4d\u0c21\u0c3f\u0c24\u0c4b \u0c15\u0c2a\u0c4d\u0c2a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Remove infected leaves, mulch with straw to prevent soil splash.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c24\u0c4a\u0c32\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c17\u0c21\u0c4d\u0c21\u0c3f\u0c24\u0c4b \u0c15\u0c2a\u0c4d\u0c2a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Captan or copper-based fungicides.", te: "\u0c15\u0c4d\u0c2f\u0c3e\u0c2a\u0c4d\u0c1f\u0c28\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c30\u0c3e\u0c17\u0c3f \u0c36\u0c3f\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30 \u0c28\u0c3e\u0c36\u0c3f\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Plant in full sun, space plants to allow fast leaf drying.", te: "\u0c0e\u0c02\u0c21 \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c28\u0c3e\u0c1f\u0c02\u0c21\u0c3f, \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c24\u0c4d\u0c35\u0c30\u0c17\u0c3e \u0c0e\u0c02\u0c21\u0c47\u0c32\u0c3e \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32 \u0c2e\u0c27\u0c4d\u0c2f \u0c26\u0c42\u0c30\u0c02 \u0c09\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Scorch weakens plants. Avoid overhead watering in early morning.", te: "\u0c06\u0c15\u0c41 \u0c0e\u0c02\u0c21\u0c21\u0c02 \u0c35\u0c32\u0c4d\u0c32 \u0c2e\u0c4a\u0c15\u0c4d\u0c15 \u0c2c\u0c32\u0c39\u0c40\u0c28\u0c2a\u0c21\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c09\u0c26\u0c2f\u0c3e\u0c28\u0c4d\u0c28\u0c47 \u0c28\u0c40\u0c30\u0c41 \u0c1a\u0c3f\u0c32\u0c15\u0c30\u0c3f\u0c02\u0c1a\u0c35\u0c26\u0c4d\u0c26\u0c41." }
  },
  27: {
    crop: { en: "Strawberry", te: "\u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c3e\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40" },
    disease: { en: "Strawberry___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c3e\u0c2c\u0c46\u0c30\u0c4d\u0c30\u0c40 \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Bright green strawberry leaves with clean runners and healthy crowns.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f." },
    causes: { en: "Good straw mulching and sandy-loam soils.", te: "\u0c2e\u0c02\u0c1a\u0c3f \u0c17\u0c21\u0c4d\u0c21\u0c3f \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c07\u0c38\u0c41\u0c15\u0c24\u0c4b \u0c15\u0c42\u0c21\u0c3f\u0c28 \u0c28\u0c47\u0c32\u0c32\u0c41." },
    treatment: { en: "None required. Maintain drip irrigation.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2c\u0c3f\u0c02\u0c26\u0c41 \u0c38\u0c47\u0c26\u0c4d\u0c2f\u0c02 \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Maintain drip irrigation.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c2c\u0c3f\u0c02\u0c26\u0c41 \u0c38\u0c47\u0c26\u0c4d\u0c2f\u0c02 \u0c15\u0c4a\u0c28\u0c38\u0c3e\u0c17\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Clean runner plants and mulch with straw to keep fruit clean.", te: "\u0c2a\u0c02\u0c21\u0c4d\u0c32\u0c28\u0c41 \u0c2e\u0c1f\u0c4d\u0c1f\u0c3f \u0c24\u0c17\u0c32\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c09\u0c02\u0c1a\u0c21\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c17\u0c21\u0c4d\u0c21\u0c3f \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Strawberry plants are healthy. Watch for gray mold during fruiting.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c15\u0c3e\u0c2f\u0c32\u0c41 \u0c15\u0c3e\u0c38\u0c47\u0c1f\u0c2a\u0c4d\u0c2a\u0c41\u0c21\u0c41 \u0c2c\u0c42\u0c1c\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41\u0c28\u0c41 \u0c17\u0c2e\u0c28\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  28: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Bacterial_spot", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c2c\u0c4d\u0c2f\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c32\u0c4d \u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Small, dark, water-soaked greasy spots on leaves with yellow halos.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c30\u0c02\u0c17\u0c41 \u0c35\u0c32\u0c2f\u0c3e\u0c32\u0c24\u0c4b \u0c15\u0c42\u0c21\u0c3f\u0c28 \u0c1a\u0c3f\u0c28\u0c4d\u0c28 \u0c28\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c1c\u0c3f\u0c21\u0c4d\u0c21\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Bacteria Xanthomonas campestris, favored by warm rainy weather.", te: "\u0c35\u0c47\u0c21\u0c3f, \u0c35\u0c30\u0c4d\u0c37\u0c2a\u0c41 \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c36\u0c3e\u0c02\u0c24\u0c4b\u0c2e\u0c4b\u0c28\u0c3e\u0c38\u0c4d \u0c2c\u0c4d\u0c2f\u0c3e\u0c15\u0c4d\u0c1f\u0c40\u0c30\u0c3f\u0c2f\u0c3e." },
    treatment: { en: "Prune lower leaves to prevent soil splash, apply copper soap.", te: "\u0c28\u0c47\u0c32 \u0c28\u0c41\u0c02\u0c21\u0c3f \u0c28\u0c40\u0c1f\u0c3f \u0c24\u0c41\u0c02\u0c2a\u0c30\u0c32\u0c41 \u0c2a\u0c21\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Prune lower leaves to prevent soil splash, apply copper soap.", te: "\u0c28\u0c47\u0c32 \u0c28\u0c41\u0c02\u0c21\u0c3f \u0c28\u0c40\u0c1f\u0c3f \u0c24\u0c41\u0c02\u0c2a\u0c30\u0c32\u0c41 \u0c2a\u0c21\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Copper octanoate or copper-mancozeb mix.", te: "\u0c30\u0c3e\u0c17\u0c3f \u0c06\u0c27\u0c3e\u0c30\u0c3f\u0c24 \u0c36\u0c3f\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30 \u0c38\u0c02\u0c39\u0c3e\u0c30\u0c3f\u0c23\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Rotate tomato crops, avoid overhead watering, use clean seeds.", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c2a\u0c02\u0c1f \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c3f\u0c21\u0c3f \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c1a\u0c3f\u0c32\u0c15\u0c30\u0c3f\u0c02\u0c2a\u0c41 \u0c38\u0c47\u0c26\u0c4d\u0c2f\u0c02 \u0c35\u0c26\u0c4d\u0c26\u0c41." },
    advisory_text: { en: "Bacterial spot defoliates tomatoes. Avoid working in fields when wet.", te: "\u0c08 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c30\u0c3e\u0c32\u0c4d\u0c1a\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c24\u0c21\u0c3f \u0c2a\u0c4a\u0c32\u0c02\u0c32\u0c4b \u0c24\u0c3f\u0c30\u0c17\u0c35\u0c26\u0c4d\u0c26\u0c41." }
  },
  29: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Early_blight", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c06\u0c15\u0c41 \u0c2e\u0c3e\u0c30\u0c4d\u0c2a\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Concentric target-board spots on older leaves, yellowing and dying tissue.", te: "\u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c2e\u0c41\u0c26\u0c3f\u0c30\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c17\u0c41\u0c02\u0c21\u0c4d\u0c30\u0c1f\u0c3f \u0c35\u0c32\u0c2f\u0c3e\u0c32 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c0e\u0c02\u0c21\u0c3f\u0c2a\u0c4b\u0c35\u0c21\u0c02." },
    causes: { en: "Fungus Alternaria solani, attacking plants in warm conditions.", te: "\u0c35\u0c47\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c06\u0c36\u0c3f\u0c02\u0c1a\u0c47 \u0c06\u0c32\u0c4d\u0c1f\u0c30\u0c4d\u0c28\u0c47\u0c30\u0c3f\u0c2f\u0c3e \u0c38\u0c4b\u0c32\u0c3e\u0c28\u0c3f \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Stake plants, apply mulch to block soil spores, spray neem oil.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c15\u0c41 \u0c15\u0c30\u0c4d\u0c30\u0c32\u0c41 \u0c15\u0c1f\u0c4d\u0c1f\u0c02\u0c21\u0c3f, \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Stake plants, apply mulch to block soil spores, spray neem oil.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c15\u0c41 \u0c15\u0c30\u0c4d\u0c30\u0c32\u0c41 \u0c15\u0c1f\u0c4d\u0c1f\u0c02\u0c21\u0c3f, \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Chlorothalonil or Mancozeb preventatively.", te: "\u0c15\u0c4d\u0c32\u0c4b\u0c30\u0c4b\u0c25\u0c32\u0c4b\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c3e\u0c02\u0c15\u0c4b\u0c1c\u0c46\u0c2c\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Provide wide spacing for airflow, irrigate at base of plants.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32 \u0c2e\u0c27\u0c4d\u0c2f \u0c24\u0c17\u0c3f\u0c28\u0c02\u0c24 \u0c26\u0c42\u0c30\u0c02 \u0c09\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c2e\u0c4a\u0c26\u0c33\u0c4d\u0c32\u0c32\u0c4b\u0c28\u0c47 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c4b\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Early blight spreads from ground up. Keep lower 12 inches pruned.", te: "\u0c08 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32 \u0c28\u0c41\u0c02\u0c21\u0c3f \u0c2a\u0c4d\u0c30\u0c3e\u0c30\u0c02\u0c2d\u0c2e\u0c35\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c35\u0c3e\u0c1f\u0c3f\u0c28\u0c3f \u0c24\u0c40\u0c38\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f." }
  },
  30: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Late_blight", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c32\u0c47\u0c1f\u0c4d \u0c2c\u0c4d\u0c32\u0c48\u0c1f\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Large dark brown oil-spots on leaves, white cottony mold below, rapid collapse.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c2a\u0c46\u0c26\u0c4d\u0c26 \u0c28\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c24\u0c21\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41, \u0c15\u0c3f\u0c02\u0c26 \u0c24\u0c46\u0c32\u0c4d\u0c32\u0c1f\u0c3f \u0c26\u0c42\u0c26\u0c3f \u0c35\u0c02\u0c1f\u0c3f \u0c2c\u0c42\u0c1c\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Oomycete Phytophthora infestans, highly active in wet, cool seasons.", te: "\u0c24\u0c21\u0c3f, \u0c1a\u0c32\u0c4d\u0c32\u0c28\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c35\u0c47\u0c17\u0c02\u0c17\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c2b\u0c48\u0c1f\u0c4b\u0c2b\u0c4d\u0c24\u0c4b\u0c30\u0c3e \u0c07\u0c28\u0c4d\u0c2b\u0c46\u0c38\u0c4d\u0c1f\u0c3e\u0c28\u0c4d\u0c38\u0c4d." },
    treatment: { en: "Remove and destroy infected plants immediately. Do not compost them.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c35\u0c46\u0c02\u0c1f\u0c28\u0c47 \u0c24\u0c40\u0c38\u0c47\u0c38\u0c3f \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c15\u0c02\u0c2a\u0c4b\u0c38\u0c4d\u0c1f\u0c4d \u0c1a\u0c47\u0c2f\u0c35\u0c26\u0c4d\u0c26\u0c41." },
    organic_solution: { en: "Remove and destroy infected plants immediately. Do not compost them.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c35\u0c46\u0c02\u0c1f\u0c28\u0c47 \u0c24\u0c40\u0c38\u0c47\u0c38\u0c3f \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c15\u0c02\u0c2a\u0c4b\u0c38\u0c4d\u0c1f\u0c4d \u0c1a\u0c47\u0c2f\u0c35\u0c26\u0c4d\u0c26\u0c41." },
    chemical_solution: { en: "Spray Chlorothalonil or Metalaxyl immediately.", te: "\u0c15\u0c4d\u0c32\u0c4b\u0c30\u0c4b\u0c25\u0c32\u0c4b\u0c28\u0c3f\u0c32\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c2e\u0c46\u0c1f\u0c3e\u0c32\u0c3e\u0c15\u0c4d\u0c38\u0c3f\u0c32\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Plant resistant cultivars, select well-aerated fields.", te: "\u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c24\u0c1f\u0c4d\u0c1f\u0c41\u0c15\u0c41\u0c28\u0c47 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f, \u0c17\u0c3e\u0c32\u0c3f \u0c24\u0c17\u0c3f\u0c32\u0c47 \u0c2a\u0c4a\u0c32\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c0e\u0c02\u0c1a\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Late blight can ruin a tomato field in days. Act fast at first sign.", te: "Late blight \u0c15\u0c4a\u0c28\u0c4d\u0c28\u0c3f \u0c30\u0c4b\u0c1c\u0c41\u0c32\u0c4d\u0c32\u0c4b\u0c28\u0c47 \u0c2a\u0c02\u0c1f\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c24\u0c4d\u0c35\u0c30\u0c17\u0c3e \u0c38\u0c4d\u0c2a\u0c02\u0c26\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." }
  },
  31: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Leaf_Mold", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c06\u0c15\u0c41 \u0c2c\u0c42\u0c1c\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Olive-green velvet mold on leaf undersides, yellow patches on top.", te: "\u0c06\u0c15\u0c41\u0c32 \u0c35\u0c46\u0c28\u0c41\u0c15 \u0c35\u0c46\u0c32\u0c4d\u0c35\u0c46\u0c1f\u0c4d \u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a \u0c2a\u0c4a\u0c30, \u0c2a\u0c48\u0c28 \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Fungus Passalora fulva, active in high humidity (>85%).", te: "\u0c05\u0c27\u0c3f\u0c15 \u0c24\u0c47\u0c2e (85% \u0c2a\u0c48\u0c17\u0c3e) \u0c09\u0c28\u0c4d\u0c28\u0c2a\u0c4d\u0c2a\u0c41\u0c21\u0c41 \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c2a\u0c3e\u0c38\u0c32\u0c4b\u0c30\u0c3e \u0c2b\u0c41\u0c32\u0c4d\u0c35\u0c3e \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Increase ventilation in greenhouses, prune leaves to reduce humidity.", te: "\u0c17\u0c3e\u0c32\u0c3f \u0c35\u0c46\u0c32\u0c41\u0c24\u0c41\u0c30\u0c41\u0c28\u0c41 \u0c2a\u0c46\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c24\u0c47\u0c2e\u0c28\u0c41 \u0c24\u0c17\u0c4d\u0c17\u0c3f\u0c02\u0c1a\u0c21\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Increase ventilation in greenhouses, prune leaves to reduce humidity.", te: "\u0c17\u0c3e\u0c32\u0c3f \u0c35\u0c46\u0c32\u0c41\u0c24\u0c41\u0c30\u0c41\u0c28\u0c41 \u0c2a\u0c46\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c24\u0c47\u0c2e\u0c28\u0c41 \u0c24\u0c17\u0c4d\u0c17\u0c3f\u0c02\u0c1a\u0c21\u0c3e\u0c28\u0c3f\u0c15\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Copper-based fungicides or sulfur dust.", te: "\u0c30\u0c3e\u0c17\u0c3f \u0c06\u0c27\u0c3e\u0c30\u0c3f\u0c24 \u0c2e\u0c02\u0c26\u0c41\u0c32\u0c41 \u0c32\u0c47\u0c26\u0c3e \u0c38\u0c32\u0c4d\u0c2b\u0c30\u0c4d \u0c2a\u0c4a\u0c21\u0c3f\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Keep relative humidity low, grow resistant tomato varieties.", te: "\u0c24\u0c47\u0c2e\u0c28\u0c41 \u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35\u0c17\u0c3e \u0c09\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c28\u0c3f\u0c30\u0c4b\u0c27\u0c15 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c0e\u0c02\u0c1a\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Leaf mold thrives in stagnant air. Pruning interior foliage helps.", te: "\u0c17\u0c3e\u0c32\u0c3f \u0c06\u0c21\u0c28\u0c3f \u0c1a\u0c4b\u0c1f\u0c4d\u0c32 \u0c08 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c2a\u0c46\u0c30\u0c41\u0c17\u0c41\u0c24\u0c41\u0c02\u0c26\u0c3f. \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c2e\u0c47\u0c32\u0c41." }
  },
  32: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Septoria_leaf_spot", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c38\u0c46\u0c2a\u0c4d\u0c1f\u0c4b\u0c30\u0c3f\u0c2f\u0c3e \u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Small circular spots with grey centers and dark brown borders on leaves.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c2c\u0c42\u0c21\u0c3f\u0c26 \u0c30\u0c02\u0c17\u0c41 \u0c15\u0c47\u0c02\u0c26\u0c4d\u0c30\u0c02, \u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c30\u0c02\u0c17\u0c41 \u0c05\u0c02\u0c1a\u0c41 \u0c17\u0c32 \u0c1a\u0c3f\u0c28\u0c4d\u0c28 \u0c17\u0c41\u0c02\u0c21\u0c4d\u0c30\u0c1f\u0c3f \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41." },
    causes: { en: "Fungus Septoria lycopersici, overwintering on crop debris.", te: "\u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c2a\u0c48 \u0c36\u0c40\u0c24\u0c3e\u0c15\u0c3e\u0c32\u0c02\u0c32\u0c4b \u0c1c\u0c40\u0c35\u0c3f\u0c02\u0c1a\u0c47 \u0c38\u0c46\u0c2a\u0c4d\u0c1f\u0c4b\u0c30\u0c3f\u0c2f\u0c3e \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Rake and destroy tomato residues, apply organic copper sprays.", te: "\u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c30\u0c3e\u0c17\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40\u0c32\u0c41 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Rake and destroy tomato residues, apply organic copper sprays.", te: "\u0c2a\u0c02\u0c1f \u0c35\u0c4d\u0c2f\u0c30\u0c4d\u0c25\u0c3e\u0c32\u0c28\u0c41 \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c30\u0c3e\u0c17\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40\u0c32\u0c41 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray Mancozeb or Chlorothalonil.", te: "\u0c2e\u0c3e\u0c02\u0c15\u0c4b\u0c1c\u0c46\u0c2c\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c15\u0c4d\u0c32\u0c4b\u0c30\u0c4b\u0c25\u0c32\u0c4b\u0c28\u0c3f\u0c32\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Avoid watering leaves, use straw mulch to block soil-born spores.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c21\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f, \u0c17\u0c21\u0c4d\u0c21\u0c3f \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Septoria does not infect fruit but defoliates plants, exposing fruit to sun scald.", te: "\u0c07\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c30\u0c3e\u0c32\u0c4d\u0c1a\u0c3f \u0c0e\u0c02\u0c21 \u0c26\u0c46\u0c2c\u0c4d\u0c2c \u0c24\u0c17\u0c3f\u0c32\u0c47\u0c32\u0c3e \u0c1a\u0c47\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f." }
  },
  33: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Spider_mites Two_spotted_spider_mite", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c0e\u0c30\u0c4d\u0c30 \u0c38\u0c3e\u0c32\u0c40\u0c21\u0c41 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Fine yellow speckling stippling on leaves, web browning, and leaf drying.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c1a\u0c3f\u0c28\u0c4d\u0c28 \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c1a\u0c41\u0c15\u0c4d\u0c15\u0c32\u0c41, \u0c15\u0c3f\u0c02\u0c26 \u0c38\u0c28\u0c4d\u0c28\u0c1f\u0c3f \u0c38\u0c3e\u0c32\u0c40\u0c21\u0c41 \u0c17\u0c42\u0c33\u0c4d\u0c33\u0c41 \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Tetranychus urticae spider mites, active in hot, dry weather.", te: "\u0c35\u0c47\u0c21\u0c3f, \u0c2a\u0c4a\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c0e\u0c30\u0c4d\u0c30 \u0c38\u0c3e\u0c32\u0c40\u0c21\u0c41 \u0c15\u0c40\u0c1f\u0c15\u0c3e\u0c32\u0c41." },
    treatment: { en: "Spray plants with high pressure water to knock off mites. Apply neem oil.", te: "\u0c28\u0c40\u0c1f\u0c3f\u0c28\u0c3f \u0c2b\u0c4b\u0c30\u0c4d\u0c38\u0c4d\u200c\u0c17\u0c3e \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c38\u0c3f \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c21\u0c17\u0c4a\u0c1f\u0c4d\u0c1f\u0c02\u0c21\u0c3f. \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Spray plants with high pressure water to knock off mites. Apply neem oil.", te: "\u0c28\u0c40\u0c1f\u0c3f\u0c28\u0c3f \u0c2b\u0c4b\u0c30\u0c4d\u0c38\u0c4d\u200c\u0c17\u0c3e \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c38\u0c3f \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c21\u0c17\u0c4a\u0c1f\u0c4d\u0c1f\u0c02\u0c21\u0c3f. \u0c35\u0c47\u0c2a \u0c28\u0c42\u0c28\u0c46 \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Abamectin or Bifenthrin if infestation is severe.", te: "\u0c24\u0c40\u0c35\u0c4d\u0c30\u0c24 \u0c0e\u0c15\u0c4d\u0c15\u0c41\u0c35\u0c17\u0c3e \u0c09\u0c02\u0c1f\u0c47 \u0c05\u0c2c\u0c3e\u0c2e\u0c46\u0c15\u0c4d\u0c1f\u0c3f\u0c28\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Introduce predatory mites, keep plants well-watered to reduce stress.", te: "\u0c2e\u0c3f\u0c24\u0c4d\u0c30 \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c28\u0c41 \u0c2a\u0c46\u0c02\u0c1a\u0c02\u0c21\u0c3f, \u0c28\u0c40\u0c1f\u0c3f \u0c0e\u0c26\u0c4d\u0c26\u0c21\u0c3f \u0c32\u0c47\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c21\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Spider mites multiply rapidly in dry dust. Keep fields weed-free.", te: "\u0c38\u0c3e\u0c32\u0c40\u0c21\u0c41 \u0c2a\u0c41\u0c30\u0c41\u0c17\u0c41\u0c32\u0c41 \u0c2a\u0c4a\u0c21\u0c3f \u0c28\u0c47\u0c32\u0c32\u0c4d\u0c32\u0c4b \u0c35\u0c47\u0c17\u0c02\u0c17\u0c3e \u0c2a\u0c46\u0c30\u0c41\u0c17\u0c41\u0c24\u0c3e\u0c2f\u0c3f. \u0c2a\u0c30\u0c3f\u0c36\u0c41\u0c2d\u0c4d\u0c30\u0c24 \u0c05\u0c35\u0c38\u0c30\u0c02." }
  },
  34: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Target_Spot", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c1f\u0c3e\u0c30\u0c4d\u0c17\u0c46\u0c1f\u0c4d \u0c2e\u0c1a\u0c4d\u0c1a \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "Moderate", te: "\u0c2e\u0c27\u0c4d\u0c2f\u0c38\u0c4d\u0c25\u0c02" },
    symptoms: { en: "Small brown spots with target-like concentric rings on leaves.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c32\u0c15\u0c4d\u0c37\u0c4d\u0c2f \u0c2c\u0c4b\u0c30\u0c4d\u0c21\u0c41 (\u0c1f\u0c3e\u0c30\u0c4d\u0c17\u0c46\u0c1f\u0c4d) \u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c35\u0c32\u0c2f\u0c3e\u0c32\u0c41 \u0c17\u0c32 \u0c17\u0c4b\u0c27\u0c41\u0c2e \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41." },
    causes: { en: "Fungus Corynespora cassiicola, active in warm humid areas.", te: "\u0c24\u0c47\u0c2e\u0c24\u0c4b \u0c15\u0c42\u0c21\u0c3f\u0c28 \u0c35\u0c47\u0c21\u0c3f \u0c35\u0c3e\u0c24\u0c3e\u0c35\u0c30\u0c23\u0c02\u0c32\u0c4b \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47 \u0c15\u0c4a\u0c30\u0c3f\u0c28\u0c47\u0c38\u0c4d\u0c2a\u0c4b\u0c30\u0c3e \u0c36\u0c40\u0c32\u0c40\u0c02\u0c26\u0c4d\u0c30\u0c02." },
    treatment: { en: "Remove infected foliage, improve soil drainage.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c24\u0c40\u0c38\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c28\u0c40\u0c1f\u0c3f \u0c2a\u0c3e\u0c30\u0c41\u0c26\u0c32 \u0c2e\u0c46\u0c30\u0c41\u0c17\u0c41\u0c2a\u0c30\u0c1a\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Remove infected foliage, improve soil drainage.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c24\u0c40\u0c38\u0c3f\u0c35\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c28\u0c40\u0c1f\u0c3f \u0c2a\u0c3e\u0c30\u0c41\u0c26\u0c32 \u0c2e\u0c46\u0c30\u0c41\u0c17\u0c41\u0c2a\u0c30\u0c1a\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Apply Azoxystrobin or Chlorothalonil.", te: "\u0c05\u0c1c\u0c4b\u0c15\u0c4d\u0c38\u0c3f\u0c38\u0c4d\u0c1f\u0c4d\u0c30\u0c4b\u0c2c\u0c3f\u0c28\u0c4d \u0c32\u0c47\u0c26\u0c3e \u0c15\u0c4d\u0c32\u0c4b\u0c30\u0c4b\u0c25\u0c32\u0c4b\u0c28\u0c3f\u0c32\u0c4d \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c1a\u0c32\u0c4d\u0c32\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Do not plant tomatoes next to papaya or cucumber which share the pathogen.", te: "\u0c2c\u0c4a\u0c2a\u0c4d\u0c2a\u0c3e\u0c2f\u0c3f \u0c32\u0c47\u0c26\u0c3e \u0c26\u0c4b\u0c38 \u0c24\u0c4b\u0c1f\u0c32 \u0c2a\u0c15\u0c4d\u0c15\u0c28 \u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c35\u0c47\u0c2f\u0c35\u0c26\u0c4d\u0c26\u0c41." },
    advisory_text: { en: "Target spot reduces leaf area. Prune lower canopy to keep foliage dry.", te: "\u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c28\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c21\u0c02 \u0c35\u0c32\u0c4d\u0c32 \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c24\u0c4d\u0c35\u0c30\u0c17\u0c3e \u0c0e\u0c02\u0c21\u0c3f\u0c2a\u0c4b\u0c24\u0c3e\u0c2f\u0c3f." }
  },
  35: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Tomato_Yellow_Leaf_Curl_Virus", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c06\u0c15\u0c41 \u0c2e\u0c41\u0c21\u0c24 \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Severe upward cupping of leaves, yellow margins, small leaves, stunting.", te: "\u0c06\u0c15\u0c41\u0c32\u0c41 \u0c2a\u0c48\u0c15\u0c3f \u0c2e\u0c41\u0c21\u0c41\u0c1a\u0c41\u0c15\u0c41\u0c2a\u0c4b\u0c35\u0c21\u0c02, \u0c05\u0c02\u0c1a\u0c41\u0c32\u0c41 \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c30\u0c02\u0c17\u0c41\u0c32\u0c4b\u0c15\u0c3f \u0c2e\u0c3e\u0c30\u0c21\u0c02, \u0c0e\u0c26\u0c41\u0c17\u0c41\u0c26\u0c32 \u0c06\u0c17\u0c21\u0c02." },
    causes: { en: "Tomato Yellow Leaf Curl Virus (TYLCV), transmitted by Bemisia tabaci whiteflies.", te: "\u0c24\u0c46\u0c32\u0c4d\u0c32\u0c26\u0c4b\u0c2e \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c32\u0c40\u0c2b\u0c4d \u0c15\u0c30\u0c4d\u0c32\u0c4d \u0c35\u0c48\u0c30\u0c38\u0c4d \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41." },
    treatment: { en: "Pull and bag infected plants instantly. Spray insecticidal soap.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c2a\u0c40\u0c15\u0c3f \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f. \u0c38\u0c2c\u0c4d\u0c2c\u0c41 \u0c26\u0c4d\u0c30\u0c3e\u0c35\u0c23\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Pull and bag infected plants instantly. Spray insecticidal soap.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c2a\u0c40\u0c15\u0c3f \u0c28\u0c3e\u0c36\u0c28\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f. \u0c38\u0c2c\u0c4d\u0c2c\u0c41 \u0c26\u0c4d\u0c30\u0c3e\u0c35\u0c23\u0c3e\u0c28\u0c4d\u0c28\u0c3f \u0c2a\u0c3f\u0c1a\u0c3f\u0c15\u0c3e\u0c30\u0c40 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "Spray systemic insecticides like Acetamiprid to kill whiteflies.", te: "\u0c26\u0c4b\u0c2e\u0c32 \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c23\u0c15\u0c41 \u0c0e\u0c38\u0c3f\u0c1f\u0c3e\u0c2e\u0c3f\u0c2a\u0c4d\u0c30\u0c3f\u0c21\u0c4d \u0c35\u0c02\u0c1f\u0c3f \u0c30\u0c38\u0c3e\u0c2f\u0c28\u0c3e\u0c32\u0c28\u0c41 \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f." },
    preventive_measures: { en: "Use insect-proof netting in nurseries, plant resistant hybrids.", te: "\u0c28\u0c3e\u0c30\u0c41\u0c2e\u0c33\u0c4d\u0c32\u0c32\u0c4b \u0c26\u0c4b\u0c2e\u0c32 \u0c28\u0c46\u0c1f\u0c4d \u0c35\u0c3e\u0c21\u0c02\u0c21\u0c3f, \u0c28\u0c3f\u0c30\u0c4b\u0c27\u0c15 \u0c30\u0c15\u0c3e\u0c32\u0c28\u0c41 \u0c0e\u0c02\u0c1a\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Whitefly control is critical to stop Yellow Leaf Curl. Protect nurseries.", te: "\u0c06\u0c15\u0c41 \u0c2e\u0c41\u0c21\u0c24 \u0c35\u0c48\u0c30\u0c38\u0c4d \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c23\u0c15\u0c41 \u0c24\u0c46\u0c32\u0c4d\u0c32\u0c26\u0c4b\u0c2e\u0c28\u0c41 \u0c05\u0c30\u0c3f\u0c15\u0c1f\u0c4d\u0c1f\u0c21\u0c02 \u0c1a\u0c3e\u0c32\u0c3e \u0c2e\u0c41\u0c16\u0c4d\u0c2f\u0c02." }
  },
  36: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___Tomato_mosaic_virus", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c2e\u0c4a\u0c1c\u0c3e\u0c2f\u0c3f\u0c15\u0c4d \u0c35\u0c48\u0c30\u0c38\u0c4d" },
    severity: { en: "High", te: "\u0c05\u0c27\u0c3f\u0c15\u0c02" },
    symptoms: { en: "Mottling green and yellow mosaic patterns on leaves, stunted fruit growth.", te: "\u0c06\u0c15\u0c41\u0c32\u0c2a\u0c48 \u0c06\u0c15\u0c41\u0c2a\u0c1a\u0c4d\u0c1a \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c38\u0c41\u0c2a\u0c41 \u0c30\u0c02\u0c17\u0c41\u0c32 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 (\u0c2e\u0c4a\u0c1c\u0c3e\u0c2f\u0c3f\u0c15\u0c4d) \u0c0f\u0c30\u0c4d\u0c2a\u0c21\u0c1f\u0c02." },
    causes: { en: "Tomato Mosaic Virus (ToMV), highly contagious through physical contact.", te: "\u0c24\u0c3e\u0c15\u0c21\u0c02 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c35\u0c3f\u0c24\u0c4d\u0c24\u0c28\u0c3e\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c35\u0c47\u0c17\u0c02\u0c17\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c02\u0c1a\u0c47 \u0c2e\u0c4a\u0c1c\u0c3e\u0c2f\u0c3f\u0c15\u0c4d \u0c35\u0c48\u0c30\u0c38\u0c4d." },
    treatment: { en: "Remove and burn infected plants. Wash hands with soap and milk before handling.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c2a\u0c40\u0c15\u0c47\u0c38\u0c3f \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c02\u0c21\u0c3f. \u0c2a\u0c28\u0c3f\u0c2e\u0c41\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c2a\u0c3e\u0c32\u0c41/\u0c38\u0c2c\u0c4d\u0c2c\u0c41\u0c24\u0c4b \u0c15\u0c21\u0c17\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "Remove and burn infected plants. Wash hands with soap and milk before handling.", te: "\u0c38\u0c4b\u0c15\u0c3f\u0c28 \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c28\u0c41 \u0c2a\u0c40\u0c15\u0c47\u0c38\u0c3f \u0c15\u0c3e\u0c32\u0c4d\u0c1a\u0c02\u0c21\u0c3f. \u0c2a\u0c28\u0c3f\u0c2e\u0c41\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c2a\u0c3e\u0c32\u0c41/\u0c38\u0c2c\u0c4d\u0c2c\u0c41\u0c24\u0c4b \u0c15\u0c21\u0c17\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "No chemical viricides exist. Control vector insects.", te: "\u0c35\u0c48\u0c30\u0c38\u0c4d \u0c28\u0c3f\u0c35\u0c3e\u0c30\u0c23\u0c15\u0c41 \u0c0e\u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c30\u0c38\u0c3e\u0c2f\u0c28 \u0c2e\u0c02\u0c26\u0c41\u0c32\u0c41 \u0c32\u0c47\u0c35\u0c41." },
    preventive_measures: { en: "Sanitize all tools with bleach, avoid smoking near tomato plants.", te: "\u0c2a\u0c28\u0c3f\u0c2e\u0c41\u0c1f\u0c4d\u0c32\u0c28\u0c41 \u0c2c\u0c4d\u0c32\u0c40\u0c1a\u0c4d\u200c\u0c24\u0c4b \u0c36\u0c41\u0c2d\u0c4d\u0c30\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f, \u0c2a\u0c4a\u0c17\u0c3e\u0c15\u0c41 \u0c09\u0c24\u0c4d\u0c2a\u0c24\u0c4d\u0c24\u0c41\u0c32\u0c28\u0c41 \u0c2e\u0c41\u0c1f\u0c4d\u0c1f\u0c35\u0c26\u0c4d\u0c26\u0c41." },
    advisory_text: { en: "Mosaic virus is extremely stable and spreads on hands and tools. Disinfect.", te: "\u0c2e\u0c4a\u0c1c\u0c3e\u0c2f\u0c3f\u0c15\u0c4d \u0c35\u0c48\u0c30\u0c38\u0c4d \u0c1a\u0c47\u0c24\u0c41\u0c32\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2a\u0c28\u0c3f\u0c2e\u0c41\u0c1f\u0c4d\u0c32 \u0c26\u0c4d\u0c35\u0c3e\u0c30\u0c3e \u0c24\u0c4d\u0c35\u0c30\u0c17\u0c3e \u0c35\u0c4d\u0c2f\u0c3e\u0c2a\u0c3f\u0c38\u0c4d\u0c24\u0c41\u0c02\u0c26\u0c3f." }
  },
  37: {
    crop: { en: "Tomato", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b" },
    disease: { en: "Tomato___healthy", te: "\u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c15\u0c30\u0c2e\u0c48\u0c28 \u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c06\u0c15\u0c41" },
    severity: { en: "Low", te: "\u0c24\u0c15\u0c4d\u0c15\u0c41\u0c35" },
    symptoms: { en: "Bushy green tomato leaves with sturdy stems and no spots or curling.", te: "\u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e, \u0c2a\u0c1a\u0c4d\u0c1a\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c0e\u0c32\u0c3e\u0c02\u0c1f\u0c3f \u0c24\u0c46\u0c17\u0c41\u0c32\u0c41 \u0c2e\u0c1a\u0c4d\u0c1a\u0c32\u0c41 \u0c32\u0c47\u0c35\u0c41." },
    causes: { en: "Optimal nitrogen fertilizer, staking, and drip irrigation.", te: "\u0c38\u0c30\u0c3f\u0c2a\u0c21\u0c3e \u0c0e\u0c30\u0c41\u0c35\u0c41\u0c32\u0c41, \u0c15\u0c30\u0c4d\u0c30\u0c32 \u0c2e\u0c26\u0c4d\u0c26\u0c24\u0c41 \u0c2e\u0c30\u0c3f\u0c2f\u0c41 \u0c2c\u0c3f\u0c02\u0c26\u0c41 \u0c38\u0c47\u0c26\u0c4d\u0c2f\u0c02." },
    treatment: { en: "None required. Maintain staking and pruning.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c21\u0c02, \u0c15\u0c30\u0c4d\u0c30\u0c32\u0c41 \u0c15\u0c1f\u0c4d\u0c1f\u0c21\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    organic_solution: { en: "None required. Maintain staking and pruning.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41. \u0c15\u0c4a\u0c2e\u0c4d\u0c2e\u0c32\u0c41 \u0c15\u0c24\u0c4d\u0c24\u0c3f\u0c30\u0c3f\u0c02\u0c1a\u0c21\u0c02, \u0c15\u0c30\u0c4d\u0c30\u0c32\u0c41 \u0c15\u0c1f\u0c4d\u0c1f\u0c21\u0c02 \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    chemical_solution: { en: "None required.", te: "\u0c0f\u0c2e\u0c40 \u0c05\u0c35\u0c38\u0c30\u0c02 \u0c32\u0c47\u0c26\u0c41." },
    preventive_measures: { en: "Keep lower leaves off the ground and mulch rows with straw.", te: "\u0c15\u0c3f\u0c02\u0c26\u0c3f \u0c06\u0c15\u0c41\u0c32\u0c41 \u0c28\u0c47\u0c32\u0c15\u0c41 \u0c24\u0c17\u0c32\u0c15\u0c41\u0c02\u0c21\u0c3e \u0c1a\u0c42\u0c38\u0c41\u0c15\u0c4b\u0c02\u0c21\u0c3f, \u0c17\u0c21\u0c4d\u0c21\u0c3f \u0c2e\u0c32\u0c4d\u0c1a\u0c3f\u0c02\u0c17\u0c4d \u0c1a\u0c47\u0c2f\u0c02\u0c21\u0c3f." },
    advisory_text: { en: "Tomato plants are in great health. Ensure regular watering as fruit develops.", te: "\u0c1f\u0c4a\u0c2e\u0c3e\u0c1f\u0c4b \u0c2e\u0c4a\u0c15\u0c4d\u0c15\u0c32\u0c41 \u0c06\u0c30\u0c4b\u0c17\u0c4d\u0c2f\u0c02\u0c17\u0c3e \u0c09\u0c28\u0c4d\u0c28\u0c3e\u0c2f\u0c3f. \u0c15\u0c3e\u0c2f\u0c32\u0c41 \u0c2a\u0c46\u0c30\u0c3f\u0c17\u0c47\u0c1f\u0c2a\u0c4d\u0c2a\u0c41\u0c21\u0c41 \u0c38\u0c30\u0c3f\u0c17\u0c4d\u0c17\u0c3e \u0c28\u0c40\u0c30\u0c41 \u0c2a\u0c46\u0c1f\u0c4d\u0c1f\u0c02\u0c21\u0c3f." }
  },
};

let localDiseaseModel = null;

function isCropCompatible(registeredCrop, predictedCrop) {
  const reg = registeredCrop.toLowerCase();
  const pred = predictedCrop.toLowerCase();
  
  if (reg.includes("apple") && pred.includes("apple")) return true;
  if (reg.includes("blueberry") && pred.includes("blueberry")) return true;
  if (reg.includes("cherry") && pred.includes("cherry")) return true;
  if ((reg.includes("corn") || reg.includes("maize")) && pred.includes("corn")) return true;
  if (reg.includes("grape") && pred.includes("grape")) return true;
  if ((reg.includes("orange") || reg.includes("citrus")) && pred.includes("orange")) return true;
  if (reg.includes("peach") && pred.includes("peach")) return true;
  if ((reg.includes("pepper") || reg.includes("capsicum") || reg.includes("chilli") || reg.includes("bell")) && pred.includes("pepper")) return true;
  if (reg.includes("potato") && pred.includes("potato")) return true;
  if (reg.includes("raspberry") && pred.includes("raspberry")) return true;
  if (reg.includes("soybean") && pred.includes("soy")) return true;
  if ((reg.includes("squash") || reg.includes("pumpkin") || reg.includes("zucchini")) && pred.includes("squash")) return true;
  if (reg.includes("strawberry") && pred.includes("strawberry")) return true;
  if (reg.includes("tomato") && pred.includes("tomato")) return true;
  
  return false;
}

async function getDoctorCatalog() {
  if (doctorCatalogCache) return doctorCatalogCache;
  try {
    const res = await fetch(`${BACKEND_URL}/api/crop-doctor/catalog`);
    if (res.ok) {
      doctorCatalogCache = await res.json();
      return doctorCatalogCache;
    }
  } catch (err) {
    console.warn("Could not fetch shared crop-doctor catalog:", err);
  }
  return null;
}

async function runLocalDiseaseDiagnosis(imageFile) {
  const isTe = currentLang === "te";
  const langKey = isTe ? "te" : "en";
  const profile = registeredFarmer || {};
  const registeredCrop = profile.crop_type || "";

  if (typeof tf === "undefined") {
    throw new Error(isTe ? "TensorFlow.js లోడ్ కాలేదు. ఇంటర్నెట్ కనెక్షన్ తనిఖీ చేయండి." : "TensorFlow.js runtime is not loaded.");
  }

  // Strictly load local/API CNN baseline (no remote unverified GitHub fallback)
  const cnnWeightSource = "local/API offline weights";
  if (!localDiseaseModel) {
    try {
      localDiseaseModel = await tf.loadLayersModel(`${BACKEND_URL}/api/models/cnn_baseline/model.json`);
    } catch (apiErr) {
      try {
        localDiseaseModel = await tf.loadLayersModel(`${BACKEND_URL}/models/cnn_baseline/model.json`);
      } catch (localErr) {
        throw new Error(
          isTe
            ? `లోకల్ CNN మోడల్ ఫైల్స్ లోడ్ కాలేదు (${localErr.message || "404"}). దయచేసి ViT (ONNX) మోడల్‌ను ఉపయోగించండి.`
            : `Local CNN baseline weights (models/cnn_baseline/model.json) failed to load (${localErr.message || "network error"}). Please switch to ViT (ONNX) or check server static files.`
        );
      }
    }
  }

  const catalogPayload = await getDoctorCatalog();
  const catalogEntries = (catalogPayload && catalogPayload.entries) || {};
  const supportedCrops = (catalogPayload && catalogPayload.supported_crops) || [];

  // Decode with EXIF orientation and composite transparent PNGs onto neutral gray canvas
  let sourceDrawable = null;
  let imgW = 0;
  let imgH = 0;
  let cleanupObjUrl = null;
  let bitmapRef = null;

  if (typeof createImageBitmap === "function") {
    try {
      bitmapRef = await createImageBitmap(imageFile, { imageOrientation: "from-image" });
      sourceDrawable = bitmapRef;
      imgW = bitmapRef.width;
      imgH = bitmapRef.height;
    } catch (_) {
      bitmapRef = null;
    }
  }
  if (!sourceDrawable) {
    const img = document.createElement("img");
    cleanupObjUrl = URL.createObjectURL(imageFile);
    img.src = cleanupObjUrl;
    await new Promise((resolve, reject) => {
      img.onload = () => resolve();
      img.onerror = () => reject(new Error("Failed to decode leaf image."));
    });
    imgW = img.naturalWidth || 224;
    imgH = img.naturalHeight || 224;
    sourceDrawable = img;
  }

  const canvas = document.createElement("canvas");
  canvas.width = 224;
  canvas.height = 224;
  const ctx2d = canvas.getContext("2d");
  ctx2d.fillStyle = "#f5f5f5";
  ctx2d.fillRect(0, 0, 224, 224);
  ctx2d.drawImage(sourceDrawable, 0, 0, 224, 224);
  const analyzedDataUrl = canvas.toDataURL("image/png");

  // Quality telemetry from drawn pixels
  const pxData = ctx2d.getImageData(0, 0, 224, 224).data;
  let greenPx = 0;
  let chloroticPx = 0;
  let brightSum = 0;
  const totalPx = pxData.length / 4;
  for (let i = 0; i < pxData.length; i += 4) {
    const r = pxData[i], g = pxData[i + 1], b = pxData[i + 2];
    brightSum += (r + g + b) / 3;
    if (g > r * 1.06 && g > b * 1.02 && g > 40) greenPx++;
    else if (r > 65 && g > 50 && r > b * 1.15 && Math.abs(r - g) <= 85) chloroticPx++;
  }
  const botanicalRatio = (greenPx + chloroticPx) / Math.max(totalPx, 1);
  const meanBrightness = brightSum / Math.max(totalPx, 1);

  if (bitmapRef && typeof bitmapRef.close === "function") bitmapRef.close();
  if (cleanupObjUrl) URL.revokeObjectURL(cleanupObjUrl);

  if (meanBrightness < 22 || meanBrightness > 243 || botanicalRatio < 0.012) {
    return {
      model_ready: true,
      diagnosis_state: "invalid",
      crop_name: null,
      disease_label: null,
      confidence: null,
      image_quality: { width: imgW, height: imgH, mean_brightness: Math.round(meanBrightness), botanical_ratio: Number(botanicalRatio.toFixed(4)) },
      supported_crops: supportedCrops,
      top_predictions: [],
      ood_rejected: true,
      consult_officer: true,
      diagnosis_message: isTe
        ? "ఈ ఫోటోలో స్పష్టమైన మొక్క ఆకు లేదా సరైన వెలుతురు గుర్తించబడలేదు."
        : "No clear plant leaf foliage or adequate daylight detected. Please upload a focused close-up leaf photo.",
      uncertainty_reasons: [isTe ? "ఆకు గుర్తించబడలేదు." : "No clear leaf detected in image."],
      symptoms: "—", causes: "—", favorable_conditions: "—", immediate_actions: "—",
      treatment: "—", organic_solution: "—", chemical_solution: "—", preventive_measures: "—",
      advisory_text: isTe ? "దయచేసి స్పష్టమైన ఆకు ఫోటో అప్‌లోడ్ చేయండి." : "Upload a clearer close-up photo of an affected leaf.",
      model_used: `CNN Baseline (Browser TF.js MobileNetV2 — ${cnnWeightSource})`,
      analyzed_image_url: analyzedDataUrl,
      attention_map_url: null,
      attention_map_available: false,
      explanation_method: "none",
      explanation_note: ""
    };
  }

  // Standard MobileNetV2 preprocessing: [-1, 1] float32 NHWC
  const prediction = tf.tidy(() => {
    const t = tf.browser.fromPixels(canvas).toFloat();
    const norm = t.sub(127.5).div(127.5).expandDims(0);
    return localDiseaseModel.predict(norm).dataSync();
  });

  const indexed = Array.from(prediction).map((p, idx) => ({ idx, p: Number(p) }));
  indexed.sort((a, b) => b.p - a.p);

  const maxIdx = indexed[0].idx;
  const maxVal = indexed[0].p;
  const secondVal = indexed[1] ? indexed[1].p : 0;
  const margin = maxVal - secondVal;

  const entry = catalogEntries[String(maxIdx)] || CROP_DISEASE_DB[maxIdx];
  if (!entry) {
    throw new Error("Invalid CNN classification index.");
  }

  const topPredictions = indexed.slice(0, 3).map(item => {
    const e = catalogEntries[String(item.idx)] || CROP_DISEASE_DB[item.idx] || {};
    return {
      class_idx: item.idx,
      catalog_id: String(item.idx),
      crop: e.crop ? e.crop[langKey] : "Unknown",
      crop_en: e.crop ? e.crop.en : "Unknown",
      disease: e.disease ? e.disease[langKey] : `Class ${item.idx}`,
      probability: Number(item.p.toFixed(4)),
      confidence: Number(item.p.toFixed(4))
    };
  });

  const predictedCropName = entry.crop.en;
  const targetSel = document.getElementById("doctorTargetCrop");
  const targetMode = targetSel ? targetSel.value : "auto";
  const requestedCrop = targetMode === "profile" ? registeredCrop : (targetMode === "auto" ? "" : targetMode);
  if (requestedCrop && requestedCrop.toLowerCase().includes("cotton")) {
    return {
      model_ready: true,
      diagnosis_state: "unsupported_crop",
      crop_name: null,
      disease_label: null,
      confidence: null,
      image_quality: { width: imgW, height: imgH },
      supported_crops: supportedCrops.filter(c => c.crop !== "Cotton"),
      top_predictions: [],
      ood_rejected: true,
      consult_officer: true,
      diagnosis_message: isTe
        ? "CNN బేస్‌లైన్ (PlantVillage 38-class) పత్తి (Cotton) పంటకు మద్దతు ఇవ్వదు. పత్తి వ్యాధుల నిర్ధారణకు దయచేసి పైన 'ViT (ONNX + Sensitivity Map)' మోడల్‌కు మారండి."
        : "CNN Baseline (PlantVillage 38-class) does NOT support Cotton. Please switch to 'ViT (ONNX + Sensitivity Map)' above for trained Cotton disease diagnosis (including Bacterial Blight).",
      uncertainty_reasons: [isTe ? "CNN బేస్‌లైన్‌లో పత్తి తరగతులు లేవు." : "CNN Baseline has no Cotton classes."],
      symptoms: "—", causes: "—", favorable_conditions: "—", immediate_actions: "—",
      treatment: "—", organic_solution: "—", chemical_solution: "—", preventive_measures: "—",
      advisory_text: isTe ? "పత్తి రోగ నిర్ధారణ కోసం ViT (ONNX) మోడల్ ఎంచుకోండి." : "Select ViT (ONNX) for trained Cotton disease diagnosis.",
      model_used: `CNN Baseline (Browser TF.js MobileNetV2 — PlantVillage 38-class only)`,
      analyzed_image_url: analyzedDataUrl,
      attention_map_url: null,
      attention_map_available: false,
      explanation_method: "none",
      explanation_note: ""
    };
  }
  const modelSupportedCrops = [
    "apple", "blueberry", "cherry", "corn", "grape", "orange",
    "peach", "pepper", "potato", "raspberry", "soybean", "squash",
    "strawberry", "tomato"
  ];
  const isRegisteredCropSupported = registeredCrop
    ? modelSupportedCrops.some(c => registeredCrop.toLowerCase().includes(c) || (registeredCrop.toLowerCase().includes("maize") && c === "corn"))
    : true;

  let activeCropFilter = "";
  let unsupportedProfileNotice = "";
  if (targetMode === "auto") {
    activeCropFilter = "";
  } else if (targetMode === "profile") {
    if (registeredCrop && isRegisteredCropSupported) {
      activeCropFilter = registeredCrop;
    } else if (registeredCrop) {
      activeCropFilter = "";
      unsupportedProfileNotice = isTe
        ? `గమనిక: మీ ప్రొఫైల్ పంట (${translateMandiTerm(registeredCrop)}) PlantVillage 14 పంటలలో లేదు కాబట్టి చిత్రం స్వయంచాలకంగా పరిశీలించబడింది.`
        : `Note: Your registered crop (${registeredCrop}) is outside the 14 PlantVillage crops, so leaf classification ran without strict profile crop filtering.`;
    }
  } else {
    activeCropFilter = targetMode;
  }

  let isCropMatch = true;
  if (activeCropFilter && activeCropFilter.trim().toLowerCase() !== "other") {
    isCropMatch = isCropCompatible(activeCropFilter, predictedCropName);
  }

  const OOD_MSP_THR = 0.45;
  const LOW_CONF_THR = 0.55;
  const MARGIN_THR = 0.12;
  const HIGH_CONF_THR = 0.85;
  const isOodRejected = maxVal < OOD_MSP_THR;
  const isLowConf = maxVal < LOW_CONF_THR;
  const isAmbiguous = margin < MARGIN_THR && maxVal < HIGH_CONF_THR;

  const uncertaintyReasons = [];
  if (isOodRejected) {
    uncertaintyReasons.push(isTe
      ? `గరిష్ట సంభావ్యత (${(maxVal * 100).toFixed(1)}%) OOD పరిమితి (45%) కంటే తక్కువగా ఉంది.`
      : `Peak probability (${(maxVal * 100).toFixed(1)}%) is below the 45% OOD cutoff — unfamiliar crop or leaf pattern.`);
  } else if (isLowConf) {
    uncertaintyReasons.push(isTe
      ? `మోడల్ సంభావ్యత (${(maxVal * 100).toFixed(1)}%) కనీస నిర్ధారణ పరిమితి (55%) కంటే తక్కువగా ఉంది.`
      : `Model probability (${(maxVal * 100).toFixed(1)}%) is below the 55% diagnostic threshold.`);
  }
  if (isAmbiguous && topPredictions.length >= 2) {
    uncertaintyReasons.push(isTe
      ? `మొదటి రెండు అంచనాలు చాలా దగ్గరగా ఉన్నాయి (వ్యత్యాసం ${(margin * 100).toFixed(1)}%).`
      : `Top candidates are too close (${topPredictions[0].disease} vs ${topPredictions[1].disease}, margin ${(margin * 100).toFixed(1)}% < 12%).`);
  }
  if (!isCropMatch && activeCropFilter) {
    uncertaintyReasons.push(isTe
      ? `చిత్రం ${entry.crop.te} ఆకుగా అంచనా వేయబడింది, కానీ ఎంచుకున్న పంట '${activeCropFilter}'.`
      : `Predicted ${predictedCropName}, which does not match selected crop '${activeCropFilter}'.`);
  }

  const confidenceMetrics = {
    softmax_probability: Number(maxVal.toFixed(4)),
    margin: Number(margin.toFixed(4)),
    calibrated: false,
    thresholds: { ood_msp: OOD_MSP_THR, low_confidence: LOW_CONF_THR, ambiguity_margin: MARGIN_THR, high_confidence: HIGH_CONF_THR },
    note: isTe
      ? "సాఫ్ట్‌మ్యాక్స్ సంభావ్యత మోడల్ స్కోరు మాత్రమే — ఇది ఖచ్చితమైన నిజ జీవిత హామీ కాదు."
      : "Softmax probability is a relative model score, not a calibrated real-world diagnostic guarantee."
  };

  if (isOodRejected || isLowConf || isAmbiguous || !isCropMatch) {
    return {
      model_ready: true,
      diagnosis_state: isOodRejected ? "ood_rejected" : "uncertain",
      crop_name: null,
      disease_label: null,
      confidence: maxVal,
      confidence_metrics: confidenceMetrics,
      image_quality: { width: imgW, height: imgH, warnings: imgW < 224 || imgH < 224 ? ["Low input resolution (<224px)."] : [] },
      supported_crops: supportedCrops,
      top_predictions: topPredictions,
      ood_rejected: isOodRejected,
      crop_mismatch: !isCropMatch,
      consult_officer: true,
      diagnosis_message: uncertaintyReasons.join(" "),
      uncertainty_reasons: uncertaintyReasons,
      reasoning: isTe
        ? `గమనించిన అంశాలు vs అంచనా: చిత్రంలో ఫీచర్ స్కోరు తక్కువగా లేదా మొదటి రెండు అంచనాల మధ్య వ్యత్యాసం తక్కువగా ఉండటంతో ఏ ఒక్క వ్యాధినీ ఖచ్చితంగా నిర్ధారించలేదు.${topPredictions.length >= 2 ? ` (${topPredictions[0].disease}: ${(topPredictions[0].confidence * 100).toFixed(1)}%, ${topPredictions[1].disease}: ${(topPredictions[1].confidence * 100).toFixed(1)}%)` : ""}`
        : `Observed vs. inferred gap: Visual confidence (${(maxVal * 100).toFixed(1)}%) or class margin (${(margin * 100).toFixed(1)}%) did not meet reliable validation thresholds.${topPredictions.length >= 2 ? ` Top alternatives remained ${topPredictions[0].disease} (${(topPredictions[0].confidence * 100).toFixed(1)}%) and ${topPredictions[1].disease} (${(topPredictions[1].confidence * 100).toFixed(1)}%).` : ""}`,
      when_to_seek_help: isTe
        ? "స్పష్టమైన పగటి వెలుతురులో ఒకే ఆకు ముందు/వెనుక ఫోటోలతో సమీప రైతు సేవా కేంద్రం (RSK) అధికారిని సంప్రదించండి."
        : "Upload a clearer single-leaf daylight close-up or consult your local RSK Agricultural Officer before any spray.",
      symptoms: "—", causes: "—", favorable_conditions: "—", immediate_actions: "—",
      treatment: "—", organic_solution: "—", chemical_solution: "—", preventive_measures: "—",
      advisory_text: isTe
        ? "వ్యాధి నిర్ధారణ ఖచ్చితంగా లేనందున మందుల సిఫార్సు ఇవ్వబడలేదు. దయచేసి స్పష్టమైన ఫోటోతో RSK అధికారిని సంప్రదించండి."
        : "No chemical or biological treatment recommended while identification is uncertain. Please consult your local RSK officer.",
      model_used: `CNN Baseline (Browser TF.js MobileNetV2 — ${cnnWeightSource})`,
      analyzed_image_url: analyzedDataUrl,
      attention_map_url: null,
      attention_map_available: false,
      explanation_method: "none",
      explanation_note: isTe
        ? "బ్రౌజర్ CNN బేస్‌లైన్‌లో అటెన్షన్ హీట్‌మ్యాప్ ఉత్పత్తి చేయబడదు."
        : "Browser MobileNetV2 CNN baseline does not output spatial attention heatmaps.",
      audio_reply_url: null
    };
  }

  const confidenceLevel = (maxVal >= HIGH_CONF_THR && margin >= 0.20) ? "high" : "moderate";
  const noteSuffix = unsupportedProfileNotice ? ` ${unsupportedProfileNotice}` : "";
  const chemFallback = isTe
    ? "ఈ వ్యాధికి భారతదేశ CIB&RC అనుమతి మరియు ఖచ్చితమైన మోతాదు డేటా ఇంకా ధృవీకరించబడలేదు. రసాయన మందు వాడే ముందు RSK అధికారిని సంప్రదించండి."
    : "Verified Indian CIB&RC chemical label registration and local dosage are not bundled. Consult your local RSK Agricultural Officer before spraying.";

  return {
    model_ready: true,
    diagnosis_state: confidenceLevel,
    model_used: `CNN Baseline (Browser TF.js MobileNetV2 — ${cnnWeightSource})`,
    crop_name: entry.crop[langKey],
    disease_label: entry.disease[langKey],
    is_healthy: Boolean(entry.is_healthy || String(entry.disease.en).toLowerCase().includes("healthy")),
    severity: entry.severity ? entry.severity[langKey] : "",
    confidence: maxVal,
    confidence_metrics: confidenceMetrics,
    image_quality: { width: imgW, height: imgH, warnings: imgW < 224 || imgH < 224 ? ["Low input resolution (<224px)."] : [] },
    supported_crops: supportedCrops,
    top_predictions: topPredictions,
    ood_rejected: false,
    consult_officer: confidenceLevel === "moderate",
    diagnosis_message: confidenceLevel === "moderate"
      ? (isTe ? "మధ్యస్థ నమ్మకం మాత్రమే — రసాయనాలు వాడే ముందు RSK నిర్ధారణ తీసుకోండి." : "Moderate confidence match only — confirm closely with a local RSK officer before treatment.")
      : "",
    reasoning: isTe
      ? `గమనించిన లక్షణాలు vs అంచనా (${(maxVal * 100).toFixed(1)}%): ${entry.symptoms[langKey]} — ఈ నమూనా '${entry.disease[langKey]}' తో సరిపోలింది.${topPredictions[1] ? ` ప్రత్యామ్నాయ అంచనా '${topPredictions[1].disease}' (${(topPredictions[1].confidence * 100).toFixed(1)}%) కంటే ${(margin * 100).toFixed(1)}% ఆధిక్యంతో ఉంది.` : ""}`
      : `Observed vs. inferred reasoning (${(maxVal * 100).toFixed(1)}% raw softmax): Visual foliage texture matched '${entry.disease[langKey]}' (${entry.symptoms[langKey]}).${topPredictions[1] ? ` Separated from runner-up '${topPredictions[1].disease}' (${(topPredictions[1].confidence * 100).toFixed(1)}%) by ${(margin * 100).toFixed(1)}%.` : ""} (Visual classification only; not a lab pathogen assay.)`,
    when_to_seek_help: isTe
      ? "లక్షణాలు వేగంగా వ్యాపిస్తుంటే లేదా ఏదైనా రసాయనం పిచికారీ చేసే ముందు సమీప RSK / వ్యవసాయ అధికారిని సంప్రదించండి."
      : "Consult a local RSK / Agricultural Officer if symptoms spread rapidly across plants or before selecting chemical pesticides.",
    symptoms: entry.symptoms[langKey],
    causes: entry.causes[langKey],
    favorable_conditions: entry.favorable_conditions ? entry.favorable_conditions[langKey] : "—",
    immediate_actions: entry.immediate_actions ? entry.immediate_actions[langKey] : "—",
    treatment: entry.treatment[langKey],
    organic_solution: entry.organic_solution[langKey],
    chemical_solution: entry.chemical_solution ? entry.chemical_solution[langKey] : chemFallback,
    preventive_measures: entry.preventive_measures[langKey],
    advisory_text: `${entry.advisory_text[langKey]}${noteSuffix}`,
    treatment_source: entry.treatment_source || "PlantVillage extension template",
    analyzed_image_url: analyzedDataUrl,
    attention_map_url: null,
    attention_map_available: false,
    explanation_method: "none",
    explanation_note: isTe
      ? "బ్రౌజర్ CNN బేస్‌లైన్ (MobileNetV2) విజువల్ హీట్‌మ్యాప్‌లను రూపొందించదు."
      : "No attention map is generated for Browser TF.js MobileNetV2 baseline; switch to ViT (ONNX) for patch sensitivity visualization.",
    audio_reply_url: null
  };
}

let selectedDoctorModel = "vit";
let doctorUserPickedModel = false;
const modelToggleVitBtn = document.getElementById("modelToggleVitBtn");
const modelToggleCnnBtn = document.getElementById("modelToggleCnnBtn");

async function refreshVitAvailabilityBanner() {
  const banner = document.getElementById("vitAvailabilityBanner");
  const statusNoteEl = document.getElementById("doctorStatusNote");
  const isTe = currentLang === "te";
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 6000);

  try {
    const res = await fetch(`${BACKEND_URL}/api/vit-status`, { signal: controller.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const status = await res.json();

    const onnxPath = status.onnx_path || "models/vit_plant_disease.onnx";
    const cropsCount = Array.isArray(status.supported_crops) ? status.supported_crops.length : 15;
    const cottonEntry = Array.isArray(status.supported_crops)
      ? status.supported_crops.find(c => c.crop === "Cotton")
      : null;
    const cottonCount = cottonEntry && Array.isArray(cottonEntry.diseases) ? cottonEntry.diseases.length : 6;
    if (statusNoteEl) {
      statusNoteEl.textContent = isTe
        ? `ViT మోడల్ (${cropsCount} పంటలు): పత్తి ఆకులు (${cottonCount} రకాలు — బాక్టీరియల్ బ్లైట్, ఆకు ముడత వైరస్ మొదలైనవి) + 14 PlantVillage ఆకు పంటలు. ఆకు ఫోటో మాత్రమే అప్‌లోడ్ చేయండి (కాయలు/కాండం కాదు).`
        : `ViT model covers ${cropsCount} supported leaf crops: Cotton (${cottonCount} classes incl. Bacterial Blight & Leaf Curl Virus) + 14 PlantVillage crops. Upload a clear single-leaf photo (not bolls/stems). Rice, Wheat, Groundnut, and Chilli Leaf Curl are not in these trained models.`;
    }

    if (!status.model_ready) {
      if (!doctorUserPickedModel && selectedDoctorModel === "vit") {
        selectedDoctorModel = "cnn";
        if (modelToggleVitBtn && modelToggleCnnBtn) {
          modelToggleVitBtn.className = "btn secondary-btn";
          modelToggleCnnBtn.className = "btn primary-btn";
        }
      }
      if (banner) {
        banner.style.display = "block";
        banner.textContent = isTe
          ? `గమనిక: ViT ONNX మోడల్ ఫైల్ (${onnxPath}) ఇంకా లేదు కాబట్టి CNN బేస్‌లైన్ (Browser TF.js) ఉపయోగించబడుతోంది.`
          : `Note: ViT ONNX file (${onnxPath}) is not loaded — using CNN Baseline (Browser TF.js).`;
      }
    } else if (banner) {
      banner.style.display = "none";
    }
  } catch (err) {
    console.warn("ViT status check failed:", err);
    if (banner) {
      banner.style.display = "block";
      banner.textContent = isTe
        ? "ViT స్థితిని తనిఖీ చేయలేకపోయాము; మీరు CNN బేస్‌లైన్ (Browser TF.js) తో ప్రయత్నించవచ్చు."
        : "Could not verify ViT ONNX backend status; you can still run Browser TF.js CNN Baseline or retry.";
    }
  } finally {
    clearTimeout(timer);
  }
}

if (modelToggleVitBtn && modelToggleCnnBtn) {
  const syncModelToggleUI = () => {
    const isVit = selectedDoctorModel === "vit";
    modelToggleVitBtn.className = isVit ? "btn primary-btn" : "btn secondary-btn";
    modelToggleCnnBtn.className = !isVit ? "btn primary-btn" : "btn secondary-btn";
    refreshVitAvailabilityBanner();
    if (validatedLeafFile && typeof triggerCropDoctorDiagnosis === "function") {
      triggerCropDoctorDiagnosis();
    } else if (lastDoctorDiagnosis) {
      resetDoctorDiagnosisToPrompt();
    }
  };
  modelToggleVitBtn.addEventListener("click", () => {
    doctorUserPickedModel = true;
    selectedDoctorModel = "vit";
    syncModelToggleUI();
  });
  modelToggleCnnBtn.addEventListener("click", () => {
    doctorUserPickedModel = true;
    selectedDoctorModel = "cnn";
    syncModelToggleUI();
  });
}

function renderDoctorDiagnosisReport(data, imageFile) {
  const resultBox = document.getElementById("diagnosisResultBox");
  if (!resultBox || !data) return;

  const isTe = currentLang === "te";
  const lblDisease = isTe ? "కనుగొనబడిన తెగులు" : "Detected Disease";
  const lblHealthy = isTe ? "ఆరోగ్య స్థితి" : "Plant Status";
  const lblCrop = isTe ? "గుర్తించిన పంట" : "Crop";
  const lblConfidence = isTe ? "మోడల్ స్కోరు (Softmax)" : "Model Score (Softmax)";
  const lblReasoning = isTe ? "విశ్లేషణ & నిర్ధారణ కారణం (లక్షణాలు vs అంచనా)" : "Diagnostic Reasoning (Observed vs. Alternatives)";
  const lblSymptoms = isTe ? "కనిపిస్తున్న లక్షణాలు" : "Visible Symptoms";
  const lblCauses = isTe ? "కారణం / వ్యాధికారకం" : "Likely Cause / Pathogen";
  const lblConditions = isTe ? "అనుకూల పరిస్థితులు" : "Encouraging Conditions";
  const lblImmediate = isTe ? "తక్షణ చర్యలు" : "Immediate Management Steps";
  const lblTreatment = isTe ? "నిర్వహణ & చికిత్స" : "Management & Sanitation";
  const lblOrganic = isTe ? "సేంద్రీయ / రసాయన రహిత పద్ధతులు" : "Organic / Non-Chemical Options";
  const lblChemical = isTe ? "రసాయన మార్గదర్శకం" : "Chemical Guidance";
  const lblPreventive = isTe ? "నివారణ & పర్యవేక్షణ" : "Prevention & Monitoring";
  const lblAiAdvice = isTe ? "సారాంశ సలహా" : "Summary Guidance";
  const lblVoice = isTe ? "వాయిస్ వివరణ" : "Spoken Explanation";
  const lblEscalate = isTe ? "వ్యవసాయ అధికారిని ఎప్పుడు సంప్రదించాలి (RSK)" : "When to Seek Help (Agricultural Officer / RSK)";
  const valEscalate = data.when_to_seek_help || (isTe
    ? "లక్షణాలు పెరిగితే లేదా ఏదైనా రసాయనం పిచికారీ చేసే ముందు సమీప రైతు సేవా కేంద్రాన్ని (RSK) సంప్రదించండి"
    : "Consult your nearest Rythu Seva Kendra (RSK) before applying chemicals or if symptoms spread");

  const diagnosisState = data.diagnosis_state || "unavailable";
  const isModelUnavailable = diagnosisState === "model_unavailable" || data.model_ready === false;
  const isInvalidImage = diagnosisState === "invalid";
  const isUncertainDiagnosis = !["high", "moderate"].includes(diagnosisState);
  const diagnosisHeading = isModelUnavailable
    ? (isTe ? "ViT ONNX మోడల్ అందుబాటులో లేదు" : "ViT ONNX Model Not Available")
    : isInvalidImage
      ? (isTe ? "చిత్రాన్ని విశ్లేషించలేకపోయాము" : "Image Rejected — Could Not Analyze")
      : diagnosisState === "moderate"
        ? (isTe ? "సాధ్యమైన తెగులు" : "Possible Disease")
        : isUncertainDiagnosis
          ? (isTe ? "నమ్మకంగా నిర్ధారించలేకపోయాము — అధికారిని సంప్రదించండి" : "Not sure — consult an agricultural officer (RSK)")
          : (data.is_healthy ? lblHealthy : lblDisease);

  const confidencePercent = data && data.confidence !== null && data.confidence !== undefined
    ? Number(data.confidence) * 100
    : NaN;
  const confidenceText = Number.isFinite(confidencePercent)
    ? `${confidencePercent.toFixed(1)}% ${lblConfidence}`
    : (isTe ? "ఖచ్చితత్వం అందుబాటులో లేదు" : "Score unavailable");

  const confMeta = data.confidence_metrics || {};
  const confDetailsLine = Number.isFinite(confidencePercent)
    ? (isTe
        ? `వ్యత్యాసం (Top-1 − Top-2): ${confMeta.margin !== undefined ? (Number(confMeta.margin) * 100).toFixed(1) + "%" : "—"} · ${confMeta.calibrated ? "కాలిబ్రేటెడ్" : "అన్‌కాలిబ్రేటెడ్ సాఫ్ట్‌మ్యాక్స్ (ఖచ్చిత హామీ కాదు)"}`
        : `Top-2 margin: ${confMeta.margin !== undefined ? (Number(confMeta.margin) * 100).toFixed(1) + "%" : "—"} · ${confMeta.calibrated ? "Conformal calibrated" : "Raw softmax score (not guaranteed accuracy)"}`)
    : "";

  const topPreds = Array.isArray(data.top_predictions) ? data.top_predictions : [];
  const altCandidates = data.ood_rejected
    ? []
    : (!isUncertainDiagnosis
        ? topPreds.slice(1).filter(p => Number(p.probability ?? p.confidence ?? 0) >= 0.03).slice(0, 2)
        : topPreds.filter(p => Number(p.probability ?? p.confidence ?? 0) >= 0.05).slice(0, 2));
  const topPredHtml = altCandidates.length > 0 ? `
    <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
      <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-ranking-star"></i> ${isTe ? (isUncertainDiagnosis ? "సాధ్యమైన అంచనాలు" : "ప్రత్యామ్నాయ అంచనాలు (Important Distinction)") : (isUncertainDiagnosis ? "Closest Supported Candidates" : "Plausible Alternative Diagnoses")}</strong>
      <div class="top-pred-list">
        ${altCandidates.map((p, idx) => {
          const pct = (Number(p.probability ?? p.confidence ?? 0) * 100).toFixed(1);
          return `
            <div class="top-pred-item">
              <div class="top-pred-row">
                <span>${idx + 1}. <strong>${p.crop || "Unknown"}</strong> — ${p.disease || "—"}</span>
                <strong>${pct}%</strong>
              </div>
              <div class="top-pred-track"><div class="top-pred-fill" style="width:${Math.min(100, Math.max(2, Number(pct)))}%;"></div></div>
            </div>
          `;
        }).join("")}
      </div>
    </div>
  ` : "";

  const predSetItems = Array.isArray(data.prediction_set) ? data.prediction_set : [];
  const targetCovPct = data.target_coverage ? Math.round(Number(data.target_coverage) * 100) : 90;
  const predSetHtml = predSetItems.length > 0 ? `
    <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
      <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-layer-group"></i> ${isTe ? `కన్ఫార్మల్ ప్రిడిక్షన్ సెట్ (${targetCovPct}% కవరేజ్)` : `Conformal Prediction Set (${targetCovPct}% Target Coverage)`}</strong>
      <div style="display:flex; flex-wrap:wrap; gap:6px; margin-top:8px;">
        ${predSetItems.map(item => `<span style="background:var(--primary-glow); color:var(--primary); padding:4px 10px; border-radius:14px; font-size:12px; font-weight:600;">${item.crop}: ${item.disease} (${(Number(item.probability) * 100).toFixed(1)}%)</span>`).join("")}
      </div>
    </div>
  ` : "";

  const iq = data.image_quality || {};
  const iqWarnings = isTe ? (iq.warnings_te || iq.warnings || []) : (iq.warnings || []);
  const iqDims = (iq.width && iq.height) ? `${iq.width}×${iq.height} px${iq.format ? ` (${iq.format})` : ""}` : "";
  const supportedList = Array.isArray(data.supported_crops) ? data.supported_crops : [];
  const supportedCount = supportedList.length || 14;
  const supportedListText = supportedList.length
    ? supportedList.map(c => isTe ? c.crop_te : c.crop).join(", ")
    : "Apple, Blueberry, Cherry, Corn (Maize), Grape, Orange, Peach, Bell Pepper, Potato, Raspberry, Soybean, Squash, Strawberry, Tomato";

  const visualTitle = data.explanation_method === "self_attention"
    ? (isTe ? "ViT సెల్ఫ్-అటెన్షన్ మ్యాప్" : "ViT Self-Attention Map")
    : (isTe ? "ప్యాచ్ ఆక్లూజన్ సెన్సిటివిటీ మ్యాప్ (సహాయక దృశ్యం)" : "Patch Occlusion Sensitivity Overlay (Explanatory Aid)");

  const cropImgSrc = data.analyzed_image_url || (imageFile ? URL.createObjectURL(imageFile) : "");
  const heatmapHtml = (data.attention_map_available && data.attention_map_url && !isUncertainDiagnosis) ? `
    <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
      <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-eye"></i> ${visualTitle}</strong>
      <p style="margin: 4px 0 10px 0; font-size: 12px; color: var(--text-muted);">${data.explanation_note || ""}</p>
      <div style="display:grid; grid-template-columns: 1fr 1fr; gap:10px;">
        <div style="text-align:center;">
          <img src="${cropImgSrc}" alt="Analyzed 224x224 leaf crop" style="width:100%; max-height:190px; object-fit:contain; border-radius:8px; border:1px solid var(--border-color);" />
          <div style="font-size:11px; color:var(--text-muted); margin-top:4px;">${isTe ? "మోడల్ విశ్లేషించిన 224×224 భాగం" : "Analyzed 224×224 Model Crop"}</div>
        </div>
        <div style="text-align:center;">
          <img src="${data.attention_map_url}" alt="Sensitivity overlay" style="width:100%; max-height:190px; object-fit:contain; border-radius:8px; border:1px solid var(--border-color);" />
          <div style="font-size:11px; color:var(--text-muted); margin-top:4px;">${isTe ? "సెన్సిటివిటీ ఓవర్‌లే" : "Sensitivity Overlay"}</div>
        </div>
      </div>
      <div class="sensitivity-legend-wrap">
        <span>${isTe ? "తక్కువ ప్రభావం" : "Low Impact"}</span>
        <div class="sensitivity-legend-bar" aria-hidden="true"></div>
        <span>${isTe ? "అధిక ప్రభావం" : "High Impact"}</span>
      </div>
    </div>
  ` : (data.explanation_note ? `
    <div class="report-section-details" style="background: var(--bg-card); padding: 10px 12px; border-radius: 8px; border: 1px solid var(--border-color); font-size:12px; color:var(--text-muted);">
      <i class="fa-solid fa-eye-slash"></i> ${data.explanation_note}
    </div>
  ` : "");

  if (!isUncertainDiagnosis && data.disease_label) {
    try {
      const history = JSON.parse(localStorage.getItem("krushakseva_diagnosis_history") || "[]");
      history.push({
        date: new Date().toISOString(),
        crop: data.crop_name || (registeredFarmer ? registeredFarmer.crop_type : "Unknown"),
        disease: data.disease_label,
        location: registeredFarmer ? registeredFarmer.location : "Unknown"
      });
      localStorage.setItem("krushakseva_diagnosis_history", JSON.stringify(history.slice(-30)));
    } catch (_) {}
  }

  const diagnosisMessage = data.diagnosis_message || "";
  const reasoningHtml = data.reasoning ? `
    <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
      <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-magnifying-glass-chart"></i> ${lblReasoning}</strong>
      <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.reasoning}</p>
    </div>
  ` : "";

  const agronomicSectionsHtml = !isUncertainDiagnosis ? `
    ${reasoningHtml}
    <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px;">
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-circle-info"></i> ${lblSymptoms}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.symptoms || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-bug"></i> ${lblCauses}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.causes || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-cloud-sun"></i> ${lblConditions}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.favorable_conditions || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-bolt"></i> ${lblImmediate}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.immediate_actions || data.treatment || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-kit-medical"></i> ${lblTreatment}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.treatment || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-seedling"></i> ${lblOrganic}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.organic_solution || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-flask"></i> ${lblChemical}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.chemical_solution || "—"}</p>
      </div>
      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-shield-halved"></i> ${lblPreventive}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">${data.preventive_measures || "—"}</p>
      </div>
    </div>
  ` : `
    ${reasoningHtml}
    <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
      <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-triangle-exclamation"></i> ${isTe ? "అనిశ్చితి కారణం & మద్దతు ఉన్న పంటలు" : "Why Identification Was Not Confirmed & Model Scope"}</strong>
      <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">
        ${isTe ? "రసాయన లేదా చికిత్స సిఫార్సులు ఖచ్చితమైన నిర్ధారణ లేకుండా చూపబడవు." : "Treatment prescriptions are withheld whenever identification is uncertain or out-of-distribution."}
        <br/><strong>${isTe ? `మద్దతు ఉన్న ${supportedCount} పంటలు (ఆకు చిత్రాలు):` : `Supported ${supportedCount} crops (leaf images):`}</strong> ${supportedListText}.
      </p>
      <div style="margin-top:8px; display:flex; gap:8px; flex-wrap:wrap;">
        <button type="button" onclick="document.getElementById('leafImageInput').click();" class="inline-action-btn-small" style="margin-top:0;">${isTe ? "మరో ఆకు ఫోటో ఎంచుకోండి" : "Upload Clearer Leaf Photo"}</button>
      </div>
    </div>
  `;

  const spokenDoctorSummary = !isUncertainDiagnosis
    ? (isTe
        ? `${lblCrop}: ${data.crop_name || ""}. ${lblDisease}: ${data.disease_label || ""}. ${lblSymptoms}: ${data.symptoms || ""}. ${lblImmediate}: ${data.immediate_actions || data.treatment || ""}. ${lblPreventive}: ${data.preventive_measures || ""}.`
        : `${lblCrop}: ${data.crop_name || ""}. ${lblDisease}: ${data.disease_label || ""}. ${lblSymptoms}: ${data.symptoms || ""}. ${lblImmediate}: ${data.immediate_actions || data.treatment || ""}. ${lblPreventive}: ${data.preventive_measures || ""}.`)
    : `${diagnosisHeading}. ${diagnosisMessage || ""} ${data.advisory_text || ""}`.trim();

  resultBox.innerHTML = `
    <div class="diagnosis-report" style="background: var(--bg-primary); border: 1px solid var(--border-color); border-radius: 12px; padding: 20px; display: flex; flex-direction: column; gap: 14px; margin-top: 16px; box-sizing: border-box;">
      <div class="report-header-badge" style="display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid var(--border-color); padding-bottom: 12px; flex-wrap: wrap; gap: 8px;">
        <div style="display:flex; flex-direction:column; gap:4px;">
          <strong style="font-size: 16px; color: ${isUncertainDiagnosis ? "#d97706" : (data.is_healthy ? "#10b981" : "var(--primary)")};"><i class="fa-solid ${isUncertainDiagnosis ? "fa-circle-question" : "fa-leaf"}"></i> ${isUncertainDiagnosis ? diagnosisHeading : `${diagnosisHeading}: ${data.disease_label || "—"}`}</strong>
          ${data.crop_name ? `<span style="font-size:13px; color:var(--text-muted); font-weight:600;">${lblCrop}: ${data.crop_name}${data.severity ? ` · ${data.severity}` : ""}</span>` : ""}
          ${data.model_used ? `<span style="font-size:11px; color:var(--text-muted);">${isTe ? "మోడల్" : "Model"}: ${data.model_used}</span>` : ""}
          ${confDetailsLine ? `<span style="font-size:11px; color:var(--text-muted);">${confDetailsLine}</span>` : ""}
        </div>
        <div style="display:flex; flex-direction:column; align-items:flex-end; gap:6px;">
          <span style="background: var(--primary-glow); color: var(--primary); padding: 4px 10px; border-radius: 20px; font-size: 12px; font-weight: 700;">${confidenceText}</span>
          <button type="button" id="doctorSpeakReportBtn" style="padding:4px 10px; font-size:11.5px; border-radius:16px; border:1px solid var(--border-color); background:var(--bg-card); color:var(--text-main); cursor:pointer; font-weight:600;"><i class="fa-solid fa-volume-high"></i> ${isTe ? "నివేదిక వినండి / మళ్లీ వినండి" : "Listen / Play Again"}</button>
          <span id="doctorTtsStatus" style="font-size:11px; color:var(--text-muted); display:none;"></span>
        </div>
      </div>
      ${diagnosisMessage ? `<div style="background:${isUncertainDiagnosis ? "rgba(245, 158, 11, 0.12)" : "var(--primary-glow)"}; color:var(--text-main); padding:10px 12px; border-radius:8px; font-size:13px; line-height:1.45;">${diagnosisMessage}</div>` : ""}
      ${agronomicSectionsHtml}
      ${topPredHtml}
      ${heatmapHtml}
      ${predSetHtml}

      <div class="report-section-details" style="background: var(--primary-glow); padding: 14px; border-radius: 8px; border: 1px solid var(--primary-glow);">
        <strong style="color: var(--primary); font-size: 13.5px;"><i class="fa-solid fa-wand-magic-sparkles"></i> ${lblAiAdvice}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-main); line-height: 1.5; font-weight: 500;">${data.advisory_text || "—"}</p>
      </div>

      <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
        <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-camera"></i> ${isTe ? "చిత్ర నాణ్యత & పరిమితులు" : "Image Quality & Limitations"}</strong>
        <p style="margin: 6px 0 0 0; font-size: 12.5px; color: var(--text-muted); line-height: 1.5;">
          ${iqDims ? `${isTe ? "రిజల్యూషన్" : "Resolution"}: ${iqDims}. ` : ""}
          ${iqWarnings.length ? iqWarnings.join(" ") : (isTe ? "చిత్ర నాణ్యత ఆమోదయోగ్యంగా ఉంది; అయినప్పటికీ ప్రయోగశాల నమూనాలపై శిక్షణ పొందిన మోడల్ అంచనాలకు మించి క్షేత్రస్థాయి పరిస్థితులు మారవచ్చు." : "Input image quality passed checks; field lighting/angles outside PlantVillage lab conditions can still reduce real-world accuracy.")}
        </p>
      </div>

      ${data.audio_reply_url ? `
        <div class="report-section-details" style="background: var(--bg-card); padding: 12px; border-radius: 8px; border: 1px solid var(--border-color);">
          <strong style="color: var(--text-main); font-size: 13px;"><i class="fa-solid fa-volume-high"></i> ${lblVoice}</strong>
          <audio controls src="${data.audio_reply_url.startsWith('data:') ? data.audio_reply_url : (BACKEND_URL + data.audio_reply_url)}" style="width:100%; margin-top:8px;"></audio>
        </div>
      ` : ""}

      <div class="report-section-details" style="background: rgba(239, 68, 68, 0.05); padding: 12px; border-radius: 8px; border: 1px solid rgba(239, 68, 68, 0.15);">
        <strong style="color: #ef4444; font-size: 13px;"><i class="fa-solid fa-phone-volume"></i> ${lblEscalate}</strong>
        <p style="margin: 6px 0 0 0; font-size: 13px; color: var(--text-muted); line-height: 1.5;">
          ${valEscalate}: <span id="rsk-escalation-contact">${
            _formatExtensionOfficeHtml(data.nearest_office)
            || (currentLang === "te" ? "సమీప RSK వివరాలు లోడ్ అవుతున్నాయి..." : "Locating nearest Rythu Seva Kendra...")
          }</span>
        </p>
      </div>
    </div>
  `;
  const docSpeakBtn = document.getElementById("doctorSpeakReportBtn");
  const docTtsStatus = document.getElementById("doctorTtsStatus");
  if (docSpeakBtn && typeof playKisanTTS === "function") {
    docSpeakBtn.addEventListener("click", () => {
      playKisanTTS(spokenDoctorSummary, {
        lang: isTe ? "te" : "en",
        statusEl: docTtsStatus,
        playAgainBtn: docSpeakBtn,
      });
    });
  }
  if (!_formatExtensionOfficeHtml(data.nearest_office)) {
    const rskLat = (registeredFarmer && registeredFarmer.latitude) || detectedLat || 17.6868;
    const rskLon = (registeredFarmer && registeredFarmer.longitude) || detectedLon || 83.2185;
    populateNearestExtensionOffice("rsk-escalation-contact", rskLat, rskLon);
  }
}

async function triggerCropDoctorDiagnosis() {
  const imageFile = validatedLeafFile || leafImageInput.files[0];
  const audioBlob = doctorBlob;
  const isTe = currentLang === "te";

  if (!imageFile && !audioBlob) {
    alert(isTe ? "దయచేసి ముందు ఆకు ఫోటోను అప్‌లోడ్ చేయండి లేదా వాయిస్ రికార్డ్ చేయండి." : "Please select a valid leaf photo or record a voice symptom description first.");
    return;
  }

  if (imageFile && !validatedLeafFile) {
    const check = await decodeAndValidateLeafFile(imageFile);
    if (!check.valid) {
      setDoctorFileFeedback(check.error, true);
      resetDoctorDiagnosisToPrompt(check.error);
      return;
    }
    validatedLeafFile = imageFile;
  }

  const reqId = ++activeDoctorRequestId;
  if (activeDoctorAbortController) {
    try { activeDoctorAbortController.abort(); } catch (_) {}
  }
  const controller = new AbortController();
  activeDoctorAbortController = controller;

  const loading = document.getElementById("diagnosisLoading");
  const resultBox = document.getElementById("diagnosisResultBox");
  loading.style.display = "block";
  resultBox.innerHTML = "";

  try {
    let response, data;
    const formData = new FormData();
    formData.append("lang", currentLang);
    formData.append("phone", registeredFarmer ? registeredFarmer.phone : "");
    if (registeredFarmer) {
      formData.append("profile", JSON.stringify(registeredFarmer));
      if (registeredFarmer.latitude) {
        formData.append("lat", registeredFarmer.latitude);
        formData.append("lon", registeredFarmer.longitude);
      }
    } else if (detectedLat) {
      formData.append("lat", detectedLat);
      formData.append("lon", detectedLon);
    }

    if (imageFile) {
      if (selectedDoctorModel === "vit") {
        const vitTargetMode = document.getElementById("doctorTargetCrop")?.value || "auto";
        const vitCropFilter = vitTargetMode === "auto"
          ? ""
          : (vitTargetMode === "profile" ? (registeredFarmer?.crop_type || "") : vitTargetMode);
        formData.append("image", imageFile);
        formData.append("target_mode", vitTargetMode);
        formData.append("registered_crop", vitCropFilter);
        const diagTimer = setTimeout(() => controller.abort(), 20000);
        try {
          response = await fetch(`${BACKEND_URL}/api/vit-diagnose`, {
            method: "POST",
            body: formData,
            signal: controller.signal
          });
        } finally {
          clearTimeout(diagTimer);
        }
        const responseType = response.headers.get("content-type") || "";
        if (responseType.includes("application/json")) {
          data = await response.json();
        } else {
          data = { error: isTe ? "ViT సర్వర్ తాత్కాలికంగా అందుబాటులో లేదు." : "ViT endpoint temporarily unavailable." };
        }
      } else {
        data = await runLocalDiseaseDiagnosis(imageFile);
        response = { ok: true };
      }
    } else {
      formData.append("audio", audioBlob, "voice.webm");
      const voiceTimer = setTimeout(() => controller.abort(), 20000);
      try {
        response = await fetch(`${BACKEND_URL}/api/voice-query`, {
          method: "POST",
          body: formData,
          signal: controller.signal
        });
      } finally {
        clearTimeout(voiceTimer);
      }
      const responseType = response.headers.get("content-type") || "";
      if (responseType.includes("application/json")) {
        data = await response.json();
      } else {
        data = { error: isTe ? "వాయిస్ సలహా సేవ తాత్కాలికంగా అందుబాటులో లేదు." : "Crop Doctor voice endpoint is temporarily unavailable." };
      }
    }

    if (reqId !== activeDoctorRequestId) return; // Discard stale response
    loading.style.display = "none";

    if (!response.ok) {
      resultBox.innerHTML = `
        <div class="report-section-details doctor-feedback-error" style="padding:14px; border-radius:10px;">
          <strong><i class="fa-solid fa-circle-xmark"></i> ${isTe ? "లోపం" : "Diagnosis Error"}:</strong> ${data.error || "Failed to diagnose leaf image."}
          <div style="margin-top:8px;"><button type="button" id="retryDoctorBtn" class="inline-action-btn-small" style="margin-top:0;">${isTe ? "మళ్లీ ప్రయత్నించండి" : "Retry"}</button></div>
        </div>`;
      document.getElementById("retryDoctorBtn")?.addEventListener("click", triggerCropDoctorDiagnosis);
      return;
    }

    lastDoctorDiagnosis = { data, imageFile: imageFile || null };
    renderDoctorDiagnosisReport(data, imageFile || null);
  } catch (err) {
    if (reqId !== activeDoctorRequestId || err.name === "AbortError") return;
    loading.style.display = "none";
    resultBox.innerHTML = `
      <div class="report-section-details doctor-feedback-error" style="padding:14px; border-radius:10px;">
        <strong><i class="fa-solid fa-triangle-exclamation"></i> ${isTe ? "కనెక్షన్ లేదా మోడల్ లోపం" : "Inference / Connection Error"}:</strong> ${err.message}
        <div style="margin-top:8px;"><button type="button" id="retryDoctorBtn" class="inline-action-btn-small" style="margin-top:0;">${isTe ? "మళ్లీ ప్రయత్నించండి" : "Retry"}</button></div>
      </div>`;
    document.getElementById("retryDoctorBtn")?.addEventListener("click", triggerCropDoctorDiagnosis);
  }
}

document.getElementById("getDiagnosisBtn").addEventListener("click", triggerCropDoctorDiagnosis);

// ---------- SMART IVR PHONE SIMULATOR ----------
let ivrSessionId = null;
let ivrActive = false;
let ivrSeconds = 0;
let ivrTimerInterval = null;
let simulatorMode = "survey";

const dialCallBtn = document.getElementById("dialCallBtn");
const hangCallBtn = document.getElementById("hangCallBtn");
const dialerKeypad = document.getElementById("dialerKeypad");
const simTranscriptBox = document.getElementById("simTranscriptBox");
const simulatorAudioPlayer = document.getElementById("simulatorAudioPlayer");
const repeatIVRReplyBtn = document.getElementById("repeatIVRReplyBtn");
let latestIVRResponse = null;

function speakIVRResponse(response, onFinished = null) {
  const text = String(response.text || "").trim();
  const language = response.language === "te" ? "te" : "en";
  let finished = false;
  const complete = () => {
    if (finished) return;
    finished = true;
    if (onFinished) onFinished();
    else if (ivrActive) document.getElementById("phone-call-status").textContent = "Select a keypad option to continue";
  };
  let browserFallbackStarted = false;
  const speakInBrowser = () => {
    if (browserFallbackStarted) return;
    browserFallbackStarted = true;
    const matchedVoice = typeof findGenuineBrowserVoice === "function" ? findGenuineBrowserVoice(language) : null;
    if (!text || !("speechSynthesis" in window) || (language === "te" && !matchedVoice)) {
      complete();
      return;
    }
    window.speechSynthesis.cancel();
    const cleaned = typeof preprocessClientTtsText === "function" ? preprocessClientTtsText(text, language) : text;
    const utterance = new SpeechSynthesisUtterance(cleaned);
    utterance.lang = language === "te" ? "te-IN" : "en-IN";
    utterance.rate = 0.94;
    if (matchedVoice) utterance.voice = matchedVoice;
    utterance.onend = complete;
    utterance.onerror = complete;
    window.speechSynthesis.speak(utterance);
  };

  latestIVRResponse = { ...response, language };
  if (repeatIVRReplyBtn) repeatIVRReplyBtn.style.display = "inline-flex";
  document.getElementById("phone-call-status").textContent = "Crop Decision Support Assistant Speaking";
  simulatorAudioPlayer.pause();
  simulatorAudioPlayer.onended = complete;
  simulatorAudioPlayer.onerror = speakInBrowser;
  if (response.audio_url) {
    simulatorAudioPlayer.src = response.audio_url.startsWith("data:")
      ? response.audio_url
      : `${BACKEND_URL}${response.audio_url}`;
    simulatorAudioPlayer.play().catch(speakInBrowser);
  } else {
    speakInBrowser();
  }
}

if (repeatIVRReplyBtn) {
  repeatIVRReplyBtn.addEventListener("click", () => {
    if (latestIVRResponse) speakIVRResponse(latestIVRResponse);
  });
}

const ivrModeSelectEl = document.getElementById("ivrModeSelect");
const proactiveSimOptionsEl = document.getElementById("proactiveSimOptions");
const proactiveQuestionBarEl = document.getElementById("proactiveQuestionBar");
const convIvrBarEl = document.getElementById("convIvrBar");
if (ivrModeSelectEl && proactiveSimOptionsEl) {
  ivrModeSelectEl.addEventListener("change", () => {
    proactiveSimOptionsEl.style.display = ivrModeSelectEl.value === "proactive_alert" ? "flex" : "none";
  });
}

dialCallBtn.addEventListener("click", async () => {
  ivrActive = true;
  ivrSeconds = 0;
  dialCallBtn.style.display = "none";
  hangCallBtn.style.display = "flex";
  dialerKeypad.style.display = "grid";
  document.getElementById("phoneCallTimer").style.display = "block";
  document.getElementById("phone-call-status").textContent = "Ringing Helpline...";
  simTranscriptBox.innerHTML = `<div class="ai-msg">Call established. Connected to Crop Decision Support Helpdesk...</div>`;
  if (proactiveQuestionBarEl) proactiveQuestionBarEl.style.display = "none";
  if (convIvrBarEl) convIvrBarEl.style.display = "none";
  
  resetChecklist();
  
  ivrTimerInterval = setInterval(() => {
    ivrSeconds++;
    const mins = String(Math.floor(ivrSeconds / 60)).padStart(2, '0');
    const secs = String(ivrSeconds % 60).padStart(2, '0');
    document.getElementById("phoneCallTimer").textContent = `${mins}:${secs}`;
  }, 1000);
  
  try {
    const ivrModeSel = document.getElementById("ivrModeSelect");
    const selectedMode = ivrModeSel ? ivrModeSel.value : "adaptive";
    const isProactive = simulatorMode !== "sos" && selectedMode === "proactive_alert";
    const isConversational = simulatorMode !== "sos" && selectedMode === "conversational_ai";
    const simPhoneInput = document.getElementById("proactiveSimPhone");
    const simCropSelect = document.getElementById("proactiveSimCrop");
    const simRiskSelect = document.getElementById("proactiveSimRisk");

    const payload = isProactive
      ? {
          phone: (simPhoneInput && simPhoneInput.value.trim()) || (registeredFarmer ? registeredFarmer.phone : ""),
          crop: simCropSelect ? simCropSelect.value : "Rice",
          risk_level: simRiskSelect ? simRiskSelect.value : "High",
          language: typeof currentLang !== "undefined" ? currentLang : "en"
        }
      : {
          phone: registeredFarmer ? registeredFarmer.phone : "",
          lat: registeredFarmer ? registeredFarmer.latitude : (detectedLat || 14.4426),
          lon: registeredFarmer ? registeredFarmer.longitude : (detectedLon || 79.9865),
          language: typeof currentLang !== "undefined" ? currentLang : "te",
          mode: selectedMode
        };
    const startUrl = simulatorMode === "sos"
      ? `${BACKEND_URL}/api/sos/web/start`
      : (isProactive
          ? `${BACKEND_URL}/api/proactive/web/start`
          : (isConversational ? `${BACKEND_URL}/api/conv-ivr/web/start` : `${BACKEND_URL}/api/ivr/web/start`));
    const response = await fetch(startUrl, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await response.json();
    ivrSessionId = data.session_sid;
    if (convIvrBarEl && isConversational) {
      convIvrBarEl.style.display = "block";
    }
    if (data.profile) {
      updateChecklist(data.profile);
    }
    
    appendSimTranscript("ai", data.text);
    speakIVRResponse(data);
  } catch (err) {
    appendSimTranscript("system", "Error connecting helpline call.");
  }
});

hangCallBtn.addEventListener("click", () => {
  hangUpHelpline();
});

function hangUpHelpline() {
  ivrActive = false;
  clearInterval(ivrTimerInterval);
  document.getElementById("phoneCallTimer").style.display = "none";
  document.getElementById("phone-call-status").textContent = "Call Terminated";
  dialCallBtn.style.display = "flex";
  hangCallBtn.style.display = "none";
  dialerKeypad.style.display = "none";
  if (proactiveQuestionBarEl) proactiveQuestionBarEl.style.display = "none";
  if (convIvrBarEl) convIvrBarEl.style.display = "none";
  simulatorAudioPlayer.pause();
  simulatorAudioPlayer.src = "";
  simulatorAudioPlayer.onended = null;
  simulatorAudioPlayer.onerror = null;
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  if (repeatIVRReplyBtn) repeatIVRReplyBtn.style.display = "none";
  appendSimTranscript("system", "Call Ended.");
  simulatorMode = "survey";
}

function appendSimTranscript(sender, text) {
  const bubble = document.createElement("div");
  bubble.className = sender === "ai" ? "chat-bubble ai-bubble" : "chat-bubble farmer-bubble";
  bubble.textContent = text;
  simTranscriptBox.appendChild(bubble);
  simTranscriptBox.scrollTop = simTranscriptBox.scrollHeight;
}

function handleSimStepResult(data) {
  if (data.profile) {
    updateChecklist(data.profile);
  }
  if (proactiveQuestionBarEl) {
    proactiveQuestionBarEl.style.display = data.awaiting_question ? "block" : "none";
  }
  appendSimTranscript("ai", data.text);
  if (data.is_finished) {
    speakIVRResponse(data, () => {
      setTimeout(() => {
        hangUpHelpline();
        appendSimTranscript("system", "Call finished! Session logged to database.");
        if (data.profile) {
          updateDashboardWithProfile(data.profile);
        }
      }, 1200);
    });
  } else {
    speakIVRResponse(data);
  }
}

document.querySelectorAll(".keypad-key").forEach(key => {
  key.addEventListener("click", async () => {
    if (!ivrActive || !ivrSessionId) return;
    const digit = key.dataset.key;
    
    appendSimTranscript("farmer", `Pressed Key: ${digit}`);
    
    try {
      const ivrModeSel = document.getElementById("ivrModeSelect");
      const selectedMode = ivrModeSel ? ivrModeSel.value : "adaptive";
      const isProactive = simulatorMode !== "sos" && selectedMode === "proactive_alert";
      const isConversational = simulatorMode !== "sos" && selectedMode === "conversational_ai";
      const stepUrl = simulatorMode === "sos"
        ? `${BACKEND_URL}/api/sos/web/step`
        : (isProactive
            ? `${BACKEND_URL}/api/proactive/web/step`
            : (isConversational ? `${BACKEND_URL}/api/conv-ivr/web/turn` : `${BACKEND_URL}/api/ivr/web/step`));
      const response = await fetch(stepUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          session_sid: ivrSessionId,
          digit: digit,
          mode: selectedMode,
          phone: registeredFarmer ? registeredFarmer.phone : "",
          lat: registeredFarmer ? registeredFarmer.latitude : (detectedLat || 14.4426),
          lon: registeredFarmer ? registeredFarmer.longitude : (detectedLon || 79.9865)
        })
      });
      const data = await response.json();
      handleSimStepResult(data);
    } catch (err) {
      appendSimTranscript("system", "Transmission error during DTMF digit processing.");
    }
  });
});

const proactiveQuestionSubmitBtn = document.getElementById("proactiveQuestionSubmitBtn");
if (proactiveQuestionSubmitBtn) {
  proactiveQuestionSubmitBtn.addEventListener("click", async () => {
    if (!ivrActive || !ivrSessionId) return;
    const inp = document.getElementById("proactiveQuestionInput");
    const qText = inp ? inp.value.trim() : "";
    if (!qText) return;
    appendSimTranscript("farmer", `Question: ${qText}`);
    if (inp) inp.value = "";
    try {
      const resp = await fetch(`${BACKEND_URL}/api/proactive/web/step`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_sid: ivrSessionId, question_text: qText })
      });
      const data = await resp.json();
      handleSimStepResult(data);
    } catch (err) {
      appendSimTranscript("system", "Error submitting simulated text question.");
    }
  });
}

const proactiveAudioSubmitBtn = document.getElementById("proactiveAudioSubmitBtn");
if (proactiveAudioSubmitBtn) {
  proactiveAudioSubmitBtn.addEventListener("click", async () => {
    if (!ivrActive || !ivrSessionId) return;
    const fileInp = document.getElementById("proactiveAudioInput");
    if (!fileInp || !fileInp.files || !fileInp.files.length) return;
    const fd = new FormData();
    fd.append("session_sid", ivrSessionId);
    fd.append("audio", fileInp.files[0]);
    appendSimTranscript("farmer", `Uploaded Audio: ${fileInp.files[0].name}`);
    try {
      const resp = await fetch(`${BACKEND_URL}/api/proactive/web/step`, {
        method: "POST",
        body: fd
      });
      const data = await resp.json();
      handleSimStepResult(data);
    } catch (err) {
      appendSimTranscript("system", "Error submitting simulated audio question.");
    }
  });
}

async function submitConvIvrTurn({ text = "", audioBlob = null, audioName = "voice.webm", language = "" } = {}) {
  if (!ivrActive || !ivrSessionId) return;
  const noteEl = document.getElementById("convIvrStatusNote");
  try {
    let resp;
    if (audioBlob) {
      appendSimTranscript("farmer", `Voice Clip: ${audioName}`);
      const fd = new FormData();
      fd.append("session_sid", ivrSessionId);
      fd.append("audio", audioBlob, audioName);
      if (language) fd.append("language", language);
      resp = await fetch(`${BACKEND_URL}/api/conv-ivr/web/turn`, { method: "POST", body: fd });
    } else {
      const clean = String(text || "").trim();
      if (!clean) return;
      appendSimTranscript("farmer", clean);
      resp = await fetch(`${BACKEND_URL}/api/conv-ivr/web/turn`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_sid: ivrSessionId, text: clean, language: language || currentLang })
      });
    }
    const data = await resp.json();
    if (data.transcript && audioBlob) {
      appendSimTranscript("system", `Transcript (${data.language || "auto"}): "${data.transcript}"`);
    }
    if (noteEl && data.latency_ms) {
      noteEl.textContent = `Mode: ${data.source_mode || "conv_ivr"} | STT ${data.latency_ms.stt_ms}ms · AI ${data.latency_ms.llm_ms}ms · TTS ${data.latency_ms.tts_ms}ms`;
    }
    handleSimStepResult(data);
  } catch (err) {
    appendSimTranscript("system", "Error during conversational IVR turn.");
  }
}

document.getElementById("convIvrSendBtn")?.addEventListener("click", () => {
  const inp = document.getElementById("convIvrTextInput");
  const txt = inp ? inp.value.trim() : "";
  if (!txt) return;
  inp.value = "";
  submitConvIvrTurn({ text: txt });
});

document.getElementById("convIvrAudioUploadBtn")?.addEventListener("click", () => {
  const fileInp = document.getElementById("convIvrAudioInput");
  const f = fileInp?.files?.[0];
  if (!f) return;
  submitConvIvrTurn({ audioBlob: f, audioName: f.name });
});

let convIvrSpeechRec = null;
document.getElementById("convIvrMicBtn")?.addEventListener("click", () => {
  const micBtn = document.getElementById("convIvrMicBtn");
  const noteEl = document.getElementById("convIvrStatusNote");
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    if (noteEl) noteEl.textContent = "Browser speech capture unavailable — type below or upload an audio clip (.wav/.mp3).";
    return;
  }
  if (convIvrSpeechRec) {
    try { convIvrSpeechRec.stop(); } catch (_) {}
    convIvrSpeechRec = null;
    micBtn?.classList.remove("listening");
    return;
  }
  const rec = new SpeechRec();
  rec.lang = currentLang === "te" ? "te-IN" : "en-IN";
  rec.continuous = true;
  rec.interimResults = true;
  rec.maxAlternatives = 1;
  convIvrSpeechRec = rec;
  let ivrTranscript = "";
  let ivrSilenceTimer = null;
  let ivrSent = false;
  const finishIvrSpeech = () => {
    if (ivrSent) return;
    ivrSent = true;
    clearTimeout(ivrSilenceTimer);
    try { rec.stop(); } catch (_) {}
    convIvrSpeechRec = null;
    micBtn?.classList.remove("listening");
    const t = ivrTranscript.trim();
    if (!t) {
      submitConvIvrTurn({ text: "" });
      return;
    }
    submitConvIvrTurn({ text: t, language: currentLang });
  };
  micBtn?.classList.add("listening");
  if (noteEl) noteEl.textContent = currentLang === "te" ? "వింటున్నాను — పూర్తి వాక్యం చెప్పి 2 సెకన్లు ఆగండి..." : "Listening — speak your full question, then pause 2s...";
  rec.onresult = (e) => {
    let f = "";
    let intr = "";
    for (let i = 0; i < (e?.results?.length || 0); i++) {
      const r = e.results[i];
      if (!r?.[0]) continue;
      if (r.isFinal) f += `${r[0].transcript} `;
      else intr += `${r[0].transcript} `;
    }
    ivrTranscript = `${f}${intr}`.trim();
    if (noteEl && ivrTranscript) noteEl.textContent = `"${ivrTranscript}"`;
    clearTimeout(ivrSilenceTimer);
    if (ivrTranscript) ivrSilenceTimer = setTimeout(finishIvrSpeech, 1800);
  };
  rec.onerror = () => {
    clearTimeout(ivrSilenceTimer);
    convIvrSpeechRec = null;
    micBtn?.classList.remove("listening");
    if (noteEl) noteEl.textContent = "Mic error/permission denied — type or upload an audio file instead.";
  };
  rec.onend = () => {
    if (!ivrSent && ivrTranscript.trim()) finishIvrSpeech();
    else {
      convIvrSpeechRec = null;
      micBtn?.classList.remove("listening");
    }
  };
  try { rec.start(); } catch (_) {}
});

function resetChecklist() {
  const keys = ["crop_type", "land_size", "soil_type", "water_availability", "problem"];
  keys.forEach(k => {
    const item = document.getElementById(`chk-${k}`);
    if (item) {
      item.classList.remove("verified");
      item.querySelector(".check-value").textContent = "—";
      item.querySelector(".check-icon i").className = "fa-regular fa-circle";
    }
  });
}

function updateChecklist(profile) {
  const mapping = {
    crop_type: profile.crop_type,
    land_size: profile.land_size,
    soil_type: profile.soil_type,
    water_availability: profile.water_availability,
    problem: profile.problem
  };
  
  for (const [key, value] of Object.entries(mapping)) {
    const item = document.getElementById(`chk-${key}`);
    if (item && value && value !== "unknown" && value !== "—") {
      item.classList.add("verified");
      item.querySelector(".check-value").textContent = value;
      item.querySelector(".check-icon i").className = "fa-solid fa-circle-check";
    }
  }
}

// ---------- FLOATING CHATBOT DIALOGUE ----------
const chatbotWidget = document.getElementById("chatbotWidget");
const toggleChatBtn = document.getElementById("toggleChatBtn");
const chatWindow = document.getElementById("chatWindow");
const closeChatBtn = document.getElementById("closeChatBtn");
const chatMessagesBox = document.getElementById("chatMessagesBox");
const chatInputText = document.getElementById("chatInputText");
const sendChatBtn = document.getElementById("sendChatBtn");

toggleChatBtn.addEventListener("click", () => {
  chatWindow.style.display = chatWindow.style.display === "none" ? "flex" : "none";
});

closeChatBtn.addEventListener("click", () => {
  chatWindow.style.display = "none";
});

sendChatBtn.addEventListener("click", () => {
  sendMessageChat();
});

chatInputText.addEventListener("keypress", (e) => {
  if (e.key === "Enter") {
    sendMessageChat();
  }
});

let isChatLoading = false;

async function sendMessageChat() {
  const text = chatInputText.value.trim();
  if (!text) return;
  if (isChatLoading) return;
  
  isChatLoading = true;
  chatInputText.disabled = true;
  sendChatBtn.disabled = true;
  
  // User bubble
  const userDiv = document.createElement("div");
  userDiv.className = "user-msg";
  userDiv.textContent = text;
  chatMessagesBox.appendChild(userDiv);
  chatInputText.value = "";
  chatMessagesBox.scrollTop = chatMessagesBox.scrollHeight;
  
  // Add to local history
  chatHistory.push({ role: "user", content: text });
  if (chatHistory.length > 10) {
    chatHistory.shift();
  }

  // Loading indicator
  const loadingDiv = document.createElement("div");
  loadingDiv.className = "ai-msg typing-indicator";
  loadingDiv.textContent = currentLang === "en" ? "Generating response..." : "సమాధానాన్ని రూపొందిస్తోంది...";
  chatMessagesBox.appendChild(loadingDiv);
  chatMessagesBox.scrollTop = chatMessagesBox.scrollHeight;
  
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 25000); // 25-second timeout
  
  try {
    const res = await fetch(`${BACKEND_URL}/api/chat`, {
      method: "POST",
      headers: getFarmerAuthHeaders(),
      body: JSON.stringify({
        message: text,
        history: chatHistory.slice(0, -1),
        phone: registeredFarmer ? registeredFarmer.phone : "",
        profile: registeredFarmer || {},
        lang: currentLang
      }),
      signal: controller.signal
    });
    
    clearTimeout(timeoutId);
    loadingDiv.remove();
    
    const aiDiv = document.createElement("div");
    aiDiv.className = "ai-msg";
    
    if (res.ok) {
      const data = await res.json();
      const chatStatusEl = document.querySelector("#chatWindow [data-translate-key='chat_status']");
      if (chatStatusEl && data.rag_status_text) {
        chatStatusEl.textContent = `Online · ${data.rag_status_text}`;
      }
      const replyText = data.reply || (currentLang === "en" ? "Unable to generate a response right now. Please try again." : "సమాధానం పొందడంలో సమస్య ఏర్పడింది. దయచేసి మళ్లీ ప్రయత్నించండి.");
      const replySpan = document.createElement("div");
      replySpan.style.whiteSpace = "pre-line";
      replySpan.textContent = replyText;
      aiDiv.appendChild(replySpan);

      if (Array.isArray(data.citations) && data.citations.length > 0) {
        const citeBox = document.createElement("div");
        citeBox.style.cssText = "margin-top:8px; padding-top:6px; border-top:1px solid var(--border-color); font-size:11px; color:var(--text-muted); display:flex; flex-wrap:wrap; gap:4px;";
        const seen = new Set();
        data.citations.forEach(c => {
          const key = `${c.source}#${c.page}`;
          if (seen.has(key)) return;
          seen.add(key);
          const pill = document.createElement("span");
          pill.style.cssText = "background:var(--primary-glow); color:var(--primary); padding:2px 6px; border-radius:4px; font-weight:600;";
          pill.textContent = currentLang === "te"
            ? `📄 ${c.source} (పేజీ ${c.page})`
            : `📄 ${c.source} (p.${c.page})`;
          citeBox.appendChild(pill);
        });
        aiDiv.appendChild(citeBox);
      }
      chatMessagesBox.appendChild(aiDiv);
      // Inline Play / Listen button on every assistant message
      const msgPlayRow = document.createElement("div");
      msgPlayRow.style.cssText = "margin-top:6px; display:flex; align-items:center; gap:8px;";
      const msgPlayBtn = document.createElement("button");
      msgPlayBtn.type = "button";
      msgPlayBtn.className = "chat-msg-play-btn";
      msgPlayBtn.style.cssText = "font-size:11px; padding:2px 8px; border-radius:12px; border:1px solid var(--border-color); background:var(--bg-primary); color:var(--primary); cursor:pointer; font-weight:600;";
      msgPlayBtn.innerHTML = `<i class="fa-solid fa-volume-high"></i> ${currentLang === "te" ? "వినండి" : "Listen"}`;
      msgPlayBtn.addEventListener("click", () => {
        if (typeof speakKisanAlertReply === "function") {
          speakKisanAlertReply(replyText);
        }
      });
      msgPlayRow.appendChild(msgPlayBtn);
      aiDiv.appendChild(msgPlayRow);

      // Add to history
      chatHistory.push({ role: "assistant", content: replyText });
      latestChatSpokenText = replyText;
      const playAgainBar = document.getElementById("chatTtsControlsBar");
      if (playAgainBar) playAgainBar.style.display = "flex";
      if (typeof speakKisanAlertReply === "function" && chatSpeakEnabled) {
        speakKisanAlertReply(replyText);
      }
    } else if (res.status === 429) {
      aiDiv.textContent = currentLang === "en" ? "AI assistant is currently busy. Please try again in a few minutes." : "AI సహాయకుడు ప్రస్తుతం బిజీగా ఉన్నారు. దయచేసి కొన్ని నిమిషాల తర్వాత మళ్లీ ప్రయత్నించండి.";
      chatMessagesBox.appendChild(aiDiv);
    } else {
      aiDiv.textContent = currentLang === "en" ? "Unable to generate a response right now. Please try again." : "సమాధానం పొందడంలో సమస్య ఏర్పడింది. దయచేసి మళ్లీ ప్రయత్నించండి.";
      chatMessagesBox.appendChild(aiDiv);
    }
  } catch (err) {
    clearTimeout(timeoutId);
    loadingDiv.remove();
    const aiDiv = document.createElement("div");
    aiDiv.className = "ai-msg";
    if (err.name === "AbortError") {
      aiDiv.textContent = currentLang === "en" ? "Request timed out. Please try again." : "సమాధానం పొందడంలో చాలా సమయం పట్టింది. దయచేసి మళ్లీ ప్రయత్నించండి.";
    } else {
      aiDiv.textContent = currentLang === "en" ? "Unable to generate a response right now. Please try again." : "సమాధానం పొందడంలో సమస్య ఏర్పడింది. దయచేసి మళ్లీ ప్రయత్నించండి.";
    }
    chatMessagesBox.appendChild(aiDiv);
  } finally {
    isChatLoading = false;
    chatInputText.disabled = false;
    sendChatBtn.disabled = false;
    chatInputText.focus();
    chatMessagesBox.scrollTop = chatMessagesBox.scrollHeight;
  }
}

// ---------- CHART.JS RENDER LOGIC ----------
function updateMarketTrendChart(cropName, trendArray, labels = null) {
  const ctx = document.getElementById("marketTrendChart").getContext("2d");
  
  if (marketTrendChartInstance) {
    marketTrendChartInstance.destroy();
  }

  const chartLabels = labels || Array.from({length: 30}, (_, i) => `Day ${i+1}`);

  marketTrendChartInstance = new Chart(ctx, {
    type: 'line',
    data: {
      labels: chartLabels,
      datasets: [{
        label: `${cropName} Mandi Rate Trend (₹ / Quintal)`,
        data: trendArray,
        borderColor: '#10b981',
        backgroundColor: 'rgba(16, 185, 129, 0.08)',
        fill: true,
        tension: 0.3
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      scales: {
        y: {
          grid: { color: 'rgba(200, 200, 200, 0.05)' },
          ticks: { color: '#94a3b8' }
        },
        x: {
          grid: { display: false },
          ticks: { display: false }
        }
      }
    }
  });
}

function updateMarketComparisonChart(cropName, markets) {
  const canvas = document.getElementById("marketTrendChart");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  if (marketTrendChartInstance) marketTrendChartInstance.destroy();

  marketTrendChartInstance = new Chart(ctx, {
    type: "bar",
    data: {
      labels: markets.map(m => m.market),
      datasets: [{
        label: `${cropName} modal price (₹ / Quintal)`,
        data: markets.map(m => Number(m.price ?? m.modal_price)),
        backgroundColor: "rgba(16, 185, 129, 0.7)",
        borderColor: "#10b981",
        borderWidth: 1,
      }],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: {
        y: { beginAtZero: false, ticks: { color: "#64748b" } },
        x: { ticks: { color: "#64748b" } },
      },
    },
  });
}

function getSeededRandom(seedStr) {
  let hash = 0;
  for (let i = 0; i < seedStr.length; i++) {
    hash = seedStr.charCodeAt(i) + ((hash << 5) - hash);
  }
  let seed = Math.abs(hash);
  return function() {
    seed = (seed * 9301 + 49297) % 233280;
    return seed / 233280;
  };
}

function calculateRevenue(yieldPerAcre, area, pricePerQuintal) {
  return Math.round(yieldPerAcre * area * pricePerQuintal);
}

function calculateTotalCost(baseCostPerAcre, area, yearMultiplier, seasonMultiplier, irrigationMultiplier) {
  return Math.round(baseCostPerAcre * area * yearMultiplier * seasonMultiplier * irrigationMultiplier);
}

function calculateNetProfit(revenue, totalCost) {
  return revenue - totalCost;
}

function calculateWaterUsage(irrigationType) {
  const irr = String(irrigationType).toLowerCase();
  if (irr.includes("drip")) {
    return 9500; 
  } else if (irr.includes("sprinkler")) {
    return 12000;
  } else if (irr.includes("flood") || irr.includes("overhead")) {
    return 16000;
  }
  return null; 
}

function getFarmAnalyticsRecord(crop, season, year, location) {
  const rand = getSeededRandom(`${crop}_${season}_${year}_${location}`);
  const area = registeredFarmer && registeredFarmer.crop_type === crop ? parseFloat(registeredFarmer.land_size_acres || 5) : 5.0;
  
  // Try to use profile irrigation if active and crop matches
  let irrigation = null;
  if (registeredFarmer && registeredFarmer.crop_type === crop && registeredFarmer.irrigation_method) {
    irrigation = registeredFarmer.irrigation_method;
  }

  // Base yields, prices, and costs per acre
  let baseYield = 20; 
  let defaultPrice = 2200; 
  let seedCostBase = 3000;
  let fertilizerCostBase = 5000;
  let pesticideCostBase = 4000;
  let labourCostBase = 8000;
  let irrigationCostBase = 3000;
  let otherCostBase = 2000;

  const cLower = crop.toLowerCase();
  if (cLower.includes("rice") || cLower.includes("paddy")) {
    baseYield = 22; 
    defaultPrice = 2300;
    seedCostBase = 2500;
    fertilizerCostBase = 5000;
    pesticideCostBase = 4500;
    labourCostBase = 9000;
    irrigationCostBase = 3500;
    otherCostBase = 1500;
  } else if (cLower.includes("wheat")) {
    baseYield = 18; 
    defaultPrice = 2400;
    seedCostBase = 3000;
    fertilizerCostBase = 4500;
    pesticideCostBase = 3500;
    labourCostBase = 8000;
    irrigationCostBase = 3000;
    otherCostBase = 1500;
  } else if (cLower.includes("maize") || cLower.includes("corn")) {
    baseYield = 25; 
    defaultPrice = 2100;
    seedCostBase = 2800;
    fertilizerCostBase = 6000;
    pesticideCostBase = 4000;
    labourCostBase = 7500;
    irrigationCostBase = 2500;
    otherCostBase = 1200;
  } else if (cLower.includes("groundnut")) {
    baseYield = 11; 
    defaultPrice = 6500;
    seedCostBase = 5000;
    fertilizerCostBase = 4000;
    pesticideCostBase = 3500;
    labourCostBase = 8500;
    irrigationCostBase = 2500;
    otherCostBase = 1500;
  } else if (cLower.includes("cotton")) {
    baseYield = 9; 
    defaultPrice = 7000;
    seedCostBase = 4000;
    fertilizerCostBase = 7000;
    pesticideCostBase = 6000;
    labourCostBase = 9500;
    irrigationCostBase = 2000;
    otherCostBase = 2000;
  } else if (cLower.includes("chickpea")) {
    baseYield = 8; 
    defaultPrice = 5300;
    seedCostBase = 3500;
    fertilizerCostBase = 3000;
    pesticideCostBase = 2500;
    labourCostBase = 7000;
    irrigationCostBase = 1500;
    otherCostBase = 1000;
  } else if (cLower.includes("mustard")) {
    baseYield = 6; 
    defaultPrice = 5450;
    seedCostBase = 1500;
    fertilizerCostBase = 3500;
    pesticideCostBase = 2000;
    labourCostBase = 6500;
    irrigationCostBase = 1500;
    otherCostBase = 1000;
  } else if (cLower.includes("potato")) {
    baseYield = 100; 
    defaultPrice = 1200;
    seedCostBase = 15000;
    fertilizerCostBase = 8000;
    pesticideCostBase = 5000;
    labourCostBase = 12000;
    irrigationCostBase = 4000;
    otherCostBase = 3000;
  } else if (cLower.includes("tomato")) {
    baseYield = 150; 
    defaultPrice = 1000;
    seedCostBase = 8000;
    fertilizerCostBase = 12000;
    pesticideCostBase = 9500;
    labourCostBase = 14000;
    irrigationCostBase = 4500;
    otherCostBase = 4000;
  } else if (cLower.includes("chilli")) {
    baseYield = 18; 
    defaultPrice = 15000;
    seedCostBase = 12000;
    fertilizerCostBase = 10000;
    pesticideCostBase = 14000;
    labourCostBase = 18000;
    irrigationCostBase = 6000;
    otherCostBase = 5000;
  }

  // Location parameters
  let locationYieldMult = 1.0;
  let locationCostMult = 1.0;
  let locationPriceMult = 1.0;
  let normalRainfall = 950;
  
  const locLower = location.toLowerCase();
  if (locLower.includes("visakhapatnam")) {
    normalRainfall = season === "Kharif" ? 1200 : 450;
    locationYieldMult = 1.05;
    locationPriceMult = 0.98;
  } else if (locLower.includes("nellore")) {
    normalRainfall = season === "Kharif" ? 1050 : 380;
    locationYieldMult = 1.12;
    locationPriceMult = 1.05;
  } else if (locLower.includes("guntur")) {
    normalRainfall = season === "Kharif" ? 900 : 250;
    locationYieldMult = 1.08;
    locationCostMult = 1.05;
  } else if (locLower.includes("vijayawada")) {
    normalRainfall = season === "Kharif" ? 950 : 280;
    locationYieldMult = 1.02;
    locationPriceMult = 1.02;
  } else if (locLower.includes("kavali")) {
    normalRainfall = season === "Kharif" ? 850 : 220;
    locationYieldMult = 0.90;
    locationCostMult = 0.95;
  }

  // Variations based on year and season
  const yearMult = year === 2026 ? 1.15 : year === 2025 ? 1.08 : 0.95;
  const seasonMult = season === "Kharif" ? 1.0 : 0.8;
  
  const livePrice = getMandiPriceForCrop(crop);
  const finalPrice = Math.round((livePrice || defaultPrice) * locationPriceMult);

  let irrigationMult = 1.0;
  if (irrigation) {
    const irrLower = irrigation.toLowerCase();
    if (irrLower.includes("drip")) {
      irrigationMult = 0.85; 
    } else if (irrLower.includes("sprinkler")) {
      irrigationMult = 0.92;
    }
  }

  const yieldPerAcre = parseFloat((baseYield * locationYieldMult * yearMult * seasonMult * (0.96 + rand() * 0.08)).toFixed(1));
  
  const seedCost = Math.round(seedCostBase * locationCostMult * yearMult * seasonMult);
  const fertilizerCost = Math.round(fertilizerCostBase * locationCostMult * yearMult * seasonMult);
  const pesticideCost = Math.round(pesticideCostBase * locationCostMult * yearMult * seasonMult);
  const labourCost = Math.round(labourCostBase * locationCostMult * yearMult * seasonMult);
  const irrigationCost = irrigation ? Math.round(irrigationCostBase * locationCostMult * yearMult * seasonMult * irrigationMult) : 0;
  const otherCost = Math.round(otherCostBase * locationCostMult * yearMult * seasonMult);
  
  const totalCostPerAcre = seedCost + fertilizerCost + pesticideCost + labourCost + irrigationCost + otherCost;
  
  const revenue = calculateRevenue(yieldPerAcre, area, finalPrice);
  const totalCost = Math.round(totalCostPerAcre * area);
  const netProfit = calculateNetProfit(revenue, totalCost);
  
  const rainObj = getMonthlyRainfallData(crop, season, year, location);
  const rainfall = rainObj.actualRain.reduce((a, b) => a + b, 0);
  const normalRainfallVal = rainObj.normalRain.reduce((a, b) => a + b, 0);
  const waterUsageVal = irrigation ? calculateWaterUsage(irrigation) : null;
  
  return {
    crop,
    season,
    year,
    location,
    areaAcres: area,
    yieldQuintalsPerAcre: yieldPerAcre,
    marketPricePerQuintal: finalPrice,
    seedCost,
    fertilizerCost,
    pesticideCost,
    labourCost,
    irrigationCost,
    otherCost,
    revenue,
    totalCost,
    netProfit,
    actualRainfallMm: rainfall,
    normalRainfallMm: normalRainfallVal,
    irrigationType: irrigation || undefined,
    waterUsage: waterUsageVal ? waterUsageVal * area : null,
    isLivePrice: Boolean(livePrice)
  };
}

function getPreviousSeason(crop, season, year) {
  const validSeasons = getCompatibleSeasons(crop);
  if (validSeasons.length === 1) {
    // Single season crop, compare with the previous year's same season
    return { season: season, year: year - 1 };
  } else {
    // Multi season crop, sequential comparison
    if (season === "Rabi") {
      return { season: "Kharif", year: year };
    } else {
      return { season: "Rabi", year: year - 1 };
    }
  }
}

function getRainfallMonthsForYear(year) {
  const isTe = currentLang === "te";
  const allMonthsEn = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const allMonthsTe = ['జనవరి', 'ఫిబ్రవరి', 'మార్చి', 'ఏప్రిల్', 'మే', 'జూన్', 'జూలై', 'ఆగస్టు', 'సెప్టెంబరు', 'అక్టోబరు', 'నవంబరు', 'డిసెంబరు'];
  
  const isCurrentYear = (year === 2026);
  const endMonth = isCurrentYear ? 8 : 12; // August is month 8
  
  return isTe ? allMonthsTe.slice(0, endMonth) : allMonthsEn.slice(0, endMonth);
}

function getMonthlyRainfallData(crop, season, year, location) {
  const isCurrentYear = (year === 2026);
  const endMonth = isCurrentYear ? 8 : 12;
  
  const rand = getSeededRandom(`${crop}_${year}_${location}_rain_yearly`);
  
  // Base normal rainfall for each month: Jan, Feb, Mar, Apr, May, Jun, Jul, Aug, Sep, Oct, Nov, Dec
  const baseRainVal = [15, 10, 20, 15, 30, 110, 190, 240, 150, 80, 20, 10];
  
  const locLower = String(location || "").toLowerCase();
  let scale = 1.0;
  if (locLower.includes("visakhapatnam")) {
    scale = 1.25;
  } else if (locLower.includes("nellore")) {
    scale = 1.1;
  } else if (locLower.includes("guntur")) {
    scale = 0.85;
  } else if (locLower.includes("vijayawada")) {
    scale = 0.9;
  } else if (locLower.includes("kavali")) {
    scale = 0.75;
  }

  const normalRain = [];
  const actualRain = [];

  for (let i = 0; i < endMonth; i++) {
    const factor = (0.85 + rand() * 0.3) * scale;
    normalRain.push(Math.round(baseRainVal[i] * factor));
    const rainYearMult = year === 2026 ? 1.02 : year === 2025 ? 0.88 : 1.06;
    actualRain.push(Math.round(baseRainVal[i] * factor * rainYearMult * (0.9 + rand() * 0.2)));
  }

  return { normalRain, actualRain };
}

let analyticsFiltersInitialized = false;

const CROP_SEASON_COMPATIBILITY = {
  "rice": ["Kharif", "Rabi"],
  "maize": ["Kharif", "Rabi"],
  "groundnut": ["Kharif", "Rabi"],
  "cotton": ["Kharif"],
  "tomato": ["Kharif", "Rabi"],
  "wheat": ["Rabi"],
  "chickpea": ["Rabi"],
  "mustard": ["Rabi"],
  "potato": ["Rabi"],
  "chilli": ["Kharif", "Rabi"]
};

function getCompatibleSeasons(crop) {
  const norm = String(crop || "").toLowerCase();
  for (const [key, seasons] of Object.entries(CROP_SEASON_COMPATIBILITY)) {
    if (norm.includes(key)) {
      return seasons;
    }
  }
  return ["Kharif", "Rabi"]; // default fallback
}

function updateSeasonFilterForCrop(cropVal, seasonSelect) {
  const validSeasons = getCompatibleSeasons(cropVal);
  const currentSelection = seasonSelect.value;
  
  seasonSelect.innerHTML = "";
  validSeasons.forEach(s => {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = currentLang === "te"
      ? (s === "Kharif" ? "ఖరీఫ్ (Kharif)" : "రబీ (Rabi)")
      : s;
    seasonSelect.appendChild(opt);
  });
  
  if (currentSelection && validSeasons.includes(currentSelection)) {
    seasonSelect.value = currentSelection;
  } else if (validSeasons.length > 0) {
    seasonSelect.value = validSeasons[0];
  }
}

function initAnalyticsFilters() {
  const yearSelect = document.getElementById("filter-year");
  const seasonSelect = document.getElementById("filter-season");
  const cropSelect = document.getElementById("filter-crop");
  const locationSelect = document.getElementById("filter-location");

  if (!yearSelect || !seasonSelect || !cropSelect || !locationSelect) return;

  // Preserve selections
  const currentYear = yearSelect.value;
  const currentSeason = seasonSelect.value;
  const currentCrop = cropSelect.value;
  const currentLocation = locationSelect.value;

  yearSelect.innerHTML = "";
  seasonSelect.innerHTML = "";
  cropSelect.innerHTML = "";
  locationSelect.innerHTML = "";

  // 1. Years
  const years = [2026, 2025, 2024];
  years.forEach(y => {
    const opt = document.createElement("option");
    opt.value = y;
    opt.textContent = y;
    yearSelect.appendChild(opt);
  });
  if (currentYear && Array.from(yearSelect.options).some(o => o.value === currentYear)) {
    yearSelect.value = currentYear;
  } else {
    yearSelect.value = "2026";
  }

  // 2. Crops (10 standard crops)
  const crops = [
    { value: "Rice", label: currentLang === "te" ? "వరి (Rice)" : "Rice" },
    { value: "Wheat", label: currentLang === "te" ? "గోధుమ (Wheat)" : "Wheat" },
    { value: "Maize", label: currentLang === "te" ? "మొక్కజొన్న (Maize)" : "Maize" },
    { value: "Groundnut", label: currentLang === "te" ? "వేరుశనగ (Groundnut)" : "Groundnut" },
    { value: "Cotton", label: currentLang === "te" ? "పత్తి (Cotton)" : "Cotton" },
    { value: "Chickpea", label: currentLang === "te" ? "శనగలు (Chickpea)" : "Chickpea" },
    { value: "Mustard", label: currentLang === "te" ? "ఆవాలు (Mustard)" : "Mustard" },
    { value: "Potato", label: currentLang === "te" ? "బంగాళాదుంప (Potato)" : "Potato" },
    { value: "Tomato", label: currentLang === "te" ? "టమోటా (Tomato)" : "Tomato" },
    { value: "Chilli", label: currentLang === "te" ? "మిరపకాయ (Chilli)" : "Chilli" }
  ];
  
  const farmerCrop = registeredFarmer ? registeredFarmer.crop_type : null;
  if (farmerCrop && !crops.some(c => c.value.toLowerCase() === farmerCrop.toLowerCase())) {
    crops.unshift({ value: farmerCrop, label: farmerCrop });
  }

  crops.forEach(c => {
    const opt = document.createElement("option");
    opt.value = c.value;
    opt.textContent = c.label;
    cropSelect.appendChild(opt);
  });

  if (currentCrop && Array.from(cropSelect.options).some(o => o.value === currentCrop)) {
    cropSelect.value = currentCrop;
  } else if (farmerCrop) {
    const found = Array.from(cropSelect.options).find(opt => opt.value.toLowerCase() === farmerCrop.toLowerCase());
    if (found) cropSelect.value = found.value;
  }

  // 3. Seasons (rebuild dynamically based on current crop selection)
  updateSeasonFilterForCrop(cropSelect.value, seasonSelect);
  if (currentSeason && getCompatibleSeasons(cropSelect.value).includes(currentSeason)) {
    seasonSelect.value = currentSeason;
  }

  // 4. Locations (Autodetected + Profile + Fallbacks)
  const locations = ["Visakhapatnam", "Nellore", "Guntur", "Vijayawada", "Kavali"];
  const farmerLoc = registeredFarmer ? registeredFarmer.location : null;
  
  function getShortLocName(locStr) {
    if (!locStr) return null;
    return locStr.split(",")[0].trim();
  }

  const shortFarmerLoc = getShortLocName(farmerLoc);
  const shortDetectedLoc = getShortLocName(detectedLocationName);

  if (shortFarmerLoc && !locations.some(l => l.toLowerCase() === shortFarmerLoc.toLowerCase())) {
    locations.unshift(shortFarmerLoc);
  }
  if (shortDetectedLoc && !locations.some(l => l.toLowerCase() === shortDetectedLoc.toLowerCase())) {
    locations.unshift(shortDetectedLoc);
  }

  locations.forEach(l => {
    const opt = document.createElement("option");
    opt.value = l;
    opt.textContent = l;
    locationSelect.appendChild(opt);
  });

  if (currentLocation && Array.from(locationSelect.options).some(o => o.value === currentLocation)) {
    locationSelect.value = currentLocation;
  } else if (shortFarmerLoc) {
    const found = Array.from(locationSelect.options).find(opt => opt.value.toLowerCase() === shortFarmerLoc.toLowerCase());
    if (found) locationSelect.value = found.value;
  } else if (shortDetectedLoc) {
    const found = Array.from(locationSelect.options).find(opt => opt.value.toLowerCase() === shortDetectedLoc.toLowerCase());
    if (found) locationSelect.value = found.value;
  }

  if (!analyticsFiltersInitialized) {
    cropSelect.addEventListener("change", () => {
      updateSeasonFilterForCrop(cropSelect.value, seasonSelect);
      renderDynamicDashboard();
    });
    
    [yearSelect, seasonSelect, locationSelect].forEach(selectEl => {
      selectEl.addEventListener("change", () => {
        renderDynamicDashboard();
      });
    });
    
    analyticsFiltersInitialized = true;
  }
}

function renderDynamicDashboard() {
  const yearSelect = document.getElementById("filter-year");
  const seasonSelect = document.getElementById("filter-season");
  const cropSelect = document.getElementById("filter-crop");
  const locationSelect = document.getElementById("filter-location");

  if (!yearSelect || !seasonSelect || !cropSelect || !locationSelect) return;

  const year = parseInt(yearSelect.value);
  const season = seasonSelect.value;
  const crop = cropSelect.value;
  const location = locationSelect.value;

  const current = getFarmAnalyticsRecord(crop, season, year, location);
  const prevSeasonObj = getPreviousSeason(crop, season, year);
  
  let prev = null;
  if (prevSeasonObj.year >= 2024) {
    prev = getFarmAnalyticsRecord(crop, prevSeasonObj.season, prevSeasonObj.year, location);
  }

  // Update Farm Area Badge
  const areaBadge = document.getElementById("analytics-farm-area");
  if (areaBadge) {
    areaBadge.textContent = currentLang === "te" 
      ? `వ్యవసాయ క్షేత్రం: ${current.areaAcres.toFixed(1)} ఎకరాలు`
      : `Farm Area: ${current.areaAcres.toFixed(1)} acres`;
  }

  // Update Data Source Badge — always label seeded analytics curves honestly as SAMPLE DATA
  const badge = document.getElementById("data-source-badge");
  if (badge) {
    badge.textContent = current.isLivePrice
      ? (currentLang === "te" ? "నమూనా డేటా (SAMPLE DATA — లైవ్ ధరతో) ℹ" : "SAMPLE DATA (Seeded Analytics + Live Price) ℹ")
      : (currentLang === "te" ? "నమూనా డేటా (SAMPLE DATA — అసలు పొలం రికార్డులు కావు) ℹ" : "SAMPLE DATA (Demo Analytics Only — Not Live Farm Records) ℹ");
    badge.style.background = "#fef3c7";
    badge.style.color = "#92400e";
    badge.title = "getFarmAnalyticsRecord and getMonthlyRainfallData use deterministic seeded demonstration values, not live farm telemetry.";
    badge.style.cursor = "help";
    badge.style.border = "1px solid #f59e0b";
  }

  // 1. Net Profit Card
  const profitValEl = document.getElementById("stat-net-profit");
  if (profitValEl) {
    const totalProfitText = currentLang === "te" 
      ? `మొత్తం: ₹${(current.netProfit / 100000).toFixed(2)} లక్షలు`
      : `Total: ₹${(current.netProfit / 100000).toFixed(2)} L`;
    profitValEl.textContent = totalProfitText;
  }
  const profitPerAcreEl = document.getElementById("stat-net-profit-per-acre");
  if (profitPerAcreEl) {
    const profitPerAcre = Math.round(current.netProfit / current.areaAcres);
    profitPerAcreEl.textContent = currentLang === "te"
      ? `లాభం: ₹${profitPerAcre.toLocaleString("en-IN")} / ఎకరం`
      : `Profit: ₹${profitPerAcre.toLocaleString("en-IN")} / acre`;
  }

  const profitChangeEl = document.getElementById("stat-net-profit-change");
  if (profitChangeEl) {
    if (prev) {
      const profitChange = ((current.netProfit - prev.netProfit) / Math.abs(prev.netProfit)) * 100;
      profitChangeEl.textContent = `${profitChange >= 0 ? "↑" : "↓"} ${Math.abs(profitChange).toFixed(0)}% vs ${currentLang === "te" ? "గత కాలం" : "previous season"}`;
      profitChangeEl.style.color = profitChange >= 0 ? "#10b981" : "#ef4444";
    } else {
      profitChangeEl.textContent = `N/A vs ${currentLang === "te" ? "గత కాలం" : "previous season"}`;
      profitChangeEl.style.color = "var(--text-muted)";
    }
  }
  const revEl = document.getElementById("stat-revenue");
  if (revEl) revEl.textContent = `₹${(current.revenue / 1000).toFixed(1)}k`;
  const costEl = document.getElementById("stat-cost");
  if (costEl) costEl.textContent = `₹${(current.totalCost / 1000).toFixed(1)}k`;

  // 2. Yield Card
  const yieldValEl = document.getElementById("stat-yield");
  if (yieldValEl) {
    yieldValEl.textContent = `${current.yieldQuintalsPerAcre} ${currentLang === "te" ? "క్వింటాళ్ళు/ఎకరం" : "quintals/acre"}`;
  }
  const yieldChangeEl = document.getElementById("stat-yield-change");
  if (yieldChangeEl) {
    if (prev) {
      const yieldChange = ((current.yieldQuintalsPerAcre - prev.yieldQuintalsPerAcre) / prev.yieldQuintalsPerAcre) * 100;
      yieldChangeEl.textContent = `${yieldChange >= 0 ? "↑" : "↓"} ${Math.abs(yieldChange).toFixed(0)}% vs ${currentLang === "te" ? "గత కాలం" : "previous season"}`;
      yieldChangeEl.style.color = yieldChange >= 0 ? "#10b981" : "#ef4444";
    } else {
      yieldChangeEl.textContent = `N/A vs ${currentLang === "te" ? "గత కాలం" : "previous season"}`;
      yieldChangeEl.style.color = "var(--text-muted)";
    }
  }

  // 3. Rainfall Card
  const rainObj = getMonthlyRainfallData(crop, season, year, location);
  const totalActualRain = rainObj.actualRain.reduce((a, b) => a + b, 0);
  const totalNormalRain = rainObj.normalRain.reduce((a, b) => a + b, 0);

  const rainValEl = document.getElementById("stat-rainfall");
  if (rainValEl) {
    rainValEl.textContent = `${totalActualRain.toLocaleString("en-IN")} mm`;
  }
  const rainCompareEl = document.getElementById("stat-rainfall-compare");
  if (rainCompareEl) {
    const diffPercent = Math.round(((totalActualRain - totalNormalRain) / totalNormalRain) * 100);
    if (diffPercent >= 0) {
      rainCompareEl.textContent = `${diffPercent}% ${currentLang === "te" ? "సగటు కంటే ఎక్కువ" : "above average"}`;
      rainCompareEl.style.color = "#10b981";
    } else {
      rainCompareEl.textContent = `${Math.abs(diffPercent)}% ${currentLang === "te" ? "సగటు కంటే తక్కువ" : "below average"}`;
      rainCompareEl.style.color = Math.abs(diffPercent) > 7 ? "#ef4444" : "#eab308";
    }
  }

  // 4. Water Efficiency Card
  const waterEfficiencyValEl = document.getElementById("stat-water-efficiency");
  const waterSavingsEl = document.getElementById("stat-water-savings");
  if (current.waterUsage) {
    if (waterEfficiencyValEl) {
      waterEfficiencyValEl.textContent = `${currentLang === "te" ? "నీటి వినియోగం" : "Water Used"}: ${(current.waterUsage / current.areaAcres).toLocaleString("en-IN")} L/acre`;
    }
    if (waterSavingsEl) {
      const irr = current.irrigationType.toLowerCase();
      if (irr.includes("drip")) {
        waterSavingsEl.textContent = currentLang === "te" ? "డ్రిప్ సిస్టమ్ ఆక్టివ్ గా ఉంది" : "Drip system active";
        waterSavingsEl.style.color = "#10b981";
      } else if (irr.includes("sprinkler")) {
        waterSavingsEl.textContent = currentLang === "te" ? "డ్రిప్‌తో 20% పొదుపు చేయవచ్చు" : "Potential Saving: 20% with drip";
        waterSavingsEl.style.color = "#eab308";
      } else {
        waterSavingsEl.textContent = currentLang === "te" ? "డ్రిప్‌తో 40% పొదుపు చేయవచ్చు" : "Potential Saving: 40% with drip";
        waterSavingsEl.style.color = "#ef4444";
      }
    }
  } else {
    if (waterEfficiencyValEl) {
      waterEfficiencyValEl.textContent = currentLang === "te" ? "నీటి సమాచారం లేదు" : "Irrigation data unavailable";
    }
    if (waterSavingsEl) {
      waterSavingsEl.textContent = "—";
      waterSavingsEl.style.color = "var(--text-muted)";
    }
  }

  // 5. Render/Update Charts
  const ctxProfit = document.getElementById("profitTrendChart").getContext("2d");
  const ctxYield = document.getElementById("yieldTrendChart").getContext("2d");
  const ctxRain = document.getElementById("rainHistoryChart").getContext("2d");

  if (profitTrendChartInstance) profitTrendChartInstance.destroy();
  if (yieldTrendChartInstance) yieldTrendChartInstance.destroy();
  if (rainHistoryChartInstance) rainHistoryChartInstance.destroy();

  const validSeasons = getCompatibleSeasons(crop);
  const seasonsList = [];
  const seasonLabels = [];
  const yearsList = [2024, 2025, 2026];
  yearsList.forEach(y => {
    validSeasons.forEach(s => {
      seasonsList.push({ season: s, year: y });
      if (s === "Kharif") {
        seasonLabels.push(currentLang === "te" ? `ఖరీఫ్ ${y}` : `Kharif ${y}`);
      } else {
        seasonLabels.push(currentLang === "te" ? `రబీ ${y}` : `Rabi ${y}`);
      }
    });
  });

  const chartRecords = seasonsList.map(s => getFarmAnalyticsRecord(crop, s.season, s.year, location));

  const profits = chartRecords.map(r => r.netProfit);
  const revenues = chartRecords.map(r => r.revenue);
  const costs = chartRecords.map(r => r.totalCost);

  profitTrendChartInstance = new Chart(ctxProfit, {
    type: 'bar',
    data: {
      labels: seasonLabels,
      datasets: [{
        label: currentLang === "te" ? 'నికర లాభాలు (₹)' : 'Net Profits (₹)',
        data: profits,
        backgroundColor: '#10b981'
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        tooltip: {
          callbacks: {
            label: function(context) {
              const idx = context.dataIndex;
              return [
                `Revenue: ₹${revenues[idx].toLocaleString("en-IN")}`,
                `Cost: ₹${costs[idx].toLocaleString("en-IN")}`,
                `Net Profit: ₹${profits[idx].toLocaleString("en-IN")}`
              ];
            }
          }
        }
      }
    }
  });

  const yields = chartRecords.map(r => r.yieldQuintalsPerAcre);
  const yieldChanges = chartRecords.map((r, i) => {
    if (i === 0) return 0;
    const prevVal = chartRecords[i - 1].yieldQuintalsPerAcre;
    return ((r.yieldQuintalsPerAcre - prevVal) / prevVal) * 100;
  });

  yieldTrendChartInstance = new Chart(ctxYield, {
    type: 'bar',
    data: {
      labels: seasonLabels,
      datasets: [{
        label: currentLang === "te" ? 'దిగుబడి (క్వింటాళ్లు/ఎకరం)' : 'Yield (quintals/acre)',
        data: yields,
        backgroundColor: '#f59e0b'
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        tooltip: {
          callbacks: {
            label: function(context) {
              const idx = context.dataIndex;
              const chg = yieldChanges[idx];
              const sign = chg >= 0 ? "+" : "";
              return [
                `Crop: ${crop}`,
                `Yield: ${yields[idx]} quintals/acre`,
                `Change: ${idx > 0 ? `${sign}${chg.toFixed(0)}%` : "N/A"}`
              ];
            }
          }
        }
      }
    }
  });

  const rainMonths = getRainfallMonthsForYear(year);

  rainHistoryChartInstance = new Chart(ctxRain, {
    type: 'line',
    data: {
      labels: rainMonths,
      datasets: [
        {
          label: currentLang === "te" ? 'నిజమైన వర్షపాతం (మిమీ)' : 'Actual Rainfall (mm)',
          data: rainObj.actualRain,
          borderColor: '#0ea5e9',
          backgroundColor: 'rgba(14, 165, 233, 0.08)',
          fill: true,
          tension: 0.3
        },
        {
          label: currentLang === "te" ? 'సాధారణ వర్షపాతం (మిమీ)' : 'Normal Rainfall (mm)',
          data: rainObj.normalRain,
          borderColor: '#94a3b8',
          borderDash: [5, 5],
          fill: false,
          tension: 0.3
        }
      ]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false
    }
  });

  // 6. Generate AI Insights List
  const insightsContainer = document.getElementById("ai-insights-list");
  if (insightsContainer) {
    insightsContainer.innerHTML = "";
    
    // Insights lists
    const bullets = [];

    // Profit changes & factors calculations
    let biggestPositive = null;
    let yieldEffect = 0;
    let priceEffect = 0;
    let costDiff = 0;
    
    if (prev) {
      const netDiff = current.netProfit - prev.netProfit;
      yieldEffect = Math.round((current.yieldQuintalsPerAcre - prev.yieldQuintalsPerAcre) * current.areaAcres * current.marketPricePerQuintal);
      priceEffect = Math.round((current.marketPricePerQuintal - prev.marketPricePerQuintal) * prev.yieldQuintalsPerAcre * current.areaAcres);
      costDiff = current.totalCost - prev.totalCost;
      
      const contributors = [
        { name: "yield", val: yieldEffect },
        { name: "price", val: priceEffect }
      ];
      const positiveContribs = contributors.filter(c => c.val > 0).sort((a, b) => b.val - a.val);
      biggestPositive = positiveContribs.length > 0 ? positiveContribs[0].name : null;

      let profitInsightText = "";
      const pDiff = ((current.netProfit - prev.netProfit) / Math.abs(prev.netProfit)) * 100;
      if (netDiff >= 0) {
        if (biggestPositive === "yield") {
          profitInsightText = costDiff > 0
            ? (currentLang === "te" ? `💰 నికర లాభం పెరిగింది ప్రధానంగా మెరుగైన దిగుబడి వల్ల, పెరిగిన ఖర్చులు ఉన్నప్పటికీ.` : `💰 Net profit increased mainly due to higher yield, while higher input and labour costs reduced the improvement.`)
            : (currentLang === "te" ? `💰 నికర లాభం పెరిగింది ప్రధానంగా మెరుగైన దిగుబడి మరియు తక్కువ ఖర్చుల వల్ల.` : `💰 Net profit increased mainly due to higher yield and optimized expenses.`);
        } else if (biggestPositive === "price") {
          profitInsightText = currentLang === "te"
            ? `💰 నికర లాభం పెరిగింది ప్రధానంగా మండి ధరలు పెరగడం వల్ల.`
            : `💰 Net profit increased mainly due to higher mandi prices.`;
        } else {
          profitInsightText = currentLang === "te"
            ? `💰 నికర లాభం పెరిగింది స్థిరమైన సీజన్ అనుకూలత కారణంగా.`
            : `💰 Net profit increased by ${pDiff.toFixed(0)}% due to seasonal optimization.`;
        }
      } else {
        profitInsightText = currentLang === "te"
          ? `💰 పెరిగిన ఉత్పత్తి ఖర్చులు లేదా తగ్గిన దిగుబడి కారణంగా నికర లాభం ${Math.abs(pDiff).toFixed(0)}% తగ్గింది.`
          : `💰 Net profit decreased by ${Math.abs(pDiff).toFixed(0)}%, mainly due to lower yields or increased cultivation expenses.`;
      }
      bullets.push(profitInsightText);
    } else {
      bullets.push(currentLang === "te" 
        ? `💰 ఈ కాలంలో ఆశించిన నికర లాభం సుమారు ₹${(current.netProfit / 100000).toFixed(2)} లక్షలు.`
        : `💰 Estimated net profit for this period is ₹${(current.netProfit / 100000).toFixed(2)} L.`);
    }

    // Yield compare
    let yieldInsightText = "";
    if (prev) {
      const yDiff = ((current.yieldQuintalsPerAcre - prev.yieldQuintalsPerAcre) / prev.yieldQuintalsPerAcre) * 100;
      yieldInsightText = yDiff >= 0
        ? (currentLang === "te" ? `📈 గత కాలంతో పోలిస్తే దిగుబడి ${yDiff.toFixed(0)}% పెరిగింది.` : `📈 Yield increased by ${yDiff.toFixed(0)}% compared with the previous season.`)
        : (currentLang === "te" ? `📉 గత కాలంతో పోలిస్తే దిగుబడి ${Math.abs(yDiff).toFixed(0)}% తగ్గింది.` : `📉 Yield decreased by ${Math.abs(yDiff).toFixed(0)}% compared with the previous season.`);
    } else {
      yieldInsightText = currentLang === "te" 
        ? `🌾 ప్రస్తుత అంచనా వేసిన దిగుబడి: ఎకరానికి ${current.yieldQuintalsPerAcre} క్వింటాళ్ళు.`
        : `🌾 Current estimated yield is ${current.yieldQuintalsPerAcre} quintals per acre.`;
    }
    bullets.push(yieldInsightText);

    // Rainfall warning/info
    const rainDiffPercent = Math.round(((current.actualRainfallMm - current.normalRainfallMm) / current.normalRainfallMm) * 100);
    if (rainDiffPercent <= -8) {
      bullets.push(currentLang === "te"
        ? `⚠ వర్షపాతం కాలానుగుణ సగటు కంటే ${Math.abs(rainDiffPercent)}% తక్కువగా ఉంది.`
        : `⚠ Rainfall is ${Math.abs(rainDiffPercent)}% below the seasonal average.`);
    } else if (rainDiffPercent >= 8) {
      bullets.push(currentLang === "te"
        ? `🌧 వర్షపాతం కాలానుగుణ సగటు కంటే ${rainDiffPercent}% ఎక్కువగా ఉంది.`
        : `🌧 Rainfall is ${rainDiffPercent}% above the seasonal average.`);
    }

    // Irrigation insight (do NOT fabricate current irrigation method if unavailable)
    if (current.irrigationType) {
      const irr = current.irrigationType.toLowerCase();
      if (irr.includes("drip")) {
        bullets.push(currentLang === "te"
          ? `💧 డ్రిప్ నీటి పారుదల అందుబాటులో ఉంది, ఇది ఎకరానికి సుమారు 35% నీటిని ఆదా చేస్తోంది.`
          : `💧 Drip irrigation is active, saving approximately 35% water per acre compared to regional flood methods.`);
      } else {
        bullets.push(currentLang === "te"
          ? `💧 వరద పద్ధతి నుండి డ్రిప్ నీటి పారుదలకు మారడం ద్వారా నీటి వినియోగాన్ని 40% వరకు తగ్గించవచ్చు.`
          : `💧 Switching from flood irrigation to drip could potentially reduce water usage by 40% and increase profit by 25%.`);
      }
    } else {
      bullets.push(currentLang === "te"
        ? `💧 డ్రిప్ నీటి పారుదల వరద పారుదలతో పోలిస్తే నీటి వాడకాన్ని తగ్గించగలదు.`
        : `💧 Drip irrigation can reduce water use compared with flood irrigation, depending on crop and field conditions.`);
    }

    // Crop Doctor disease history
    let diseaseInsight = "";
    try {
      const history = JSON.parse(localStorage.getItem("krushakseva_diagnosis_history") || "[]");
      const cropIncidents = history.filter(h => h.crop.toLowerCase().includes(crop.toLowerCase()));
      if (cropIncidents.length > 0) {
        const counts = {};
        cropIncidents.forEach(c => { counts[c.disease] = (counts[c.disease] || 0) + 1; });
        let mostCommon = "";
        let maxCount = 0;
        for (const [d, count] of Object.entries(counts)) {
          if (count > maxCount) {
            maxCount = count;
            mostCommon = d;
          }
        }
        diseaseInsight = currentLang === "te"
          ? `🐛 పంట వైద్యుడు ఈ సీజన్‌లో ${cropIncidents.length} తెగులు సంఘటనలను రికార్డ్ చేసారు. సాధారణంగా కనుగొన్నది: ${mostCommon}.`
          : `🌱 ${cropIncidents.length} disease incident(s) were recorded this season, with ${mostCommon} being the most common.`;
      } else {
        diseaseInsight = currentLang === "te"
          ? `🌱 ఈ కాలంలో తెగుళ్ల రికార్డు అందుబాటులో లేదు.`
          : `🌱 No crop disease history is available for this period.`;
      }
    } catch (e) {
      diseaseInsight = currentLang === "te" 
        ? `🌱 ఈ కాలంలో తెగుళ్ల రికార్డు అందుబాటులో లేదు.`
        : `🌱 No crop disease history is available for this period.`;
    }
    bullets.push(diseaseInsight);

    // Render bullets list
    bullets.forEach(txt => {
      const div = document.createElement("div");
      div.style.display = "flex";
      div.style.alignItems = "flex-start";
      div.style.gap = "8px";
      div.innerHTML = `<span style="color:var(--primary); font-weight:700;">•</span><span>${txt}</span>`;
      insightsContainer.appendChild(div);
    });
  }

  // 7. Generate Profit Factor Breakdown
  const factorsContainer = document.getElementById("profit-factors-container");
  if (factorsContainer) {
    factorsContainer.innerHTML = "";
    if (prev) {
      const netDiff = current.netProfit - prev.netProfit;
      
      const yieldEffect = Math.round((current.yieldQuintalsPerAcre - prev.yieldQuintalsPerAcre) * current.areaAcres * current.marketPricePerQuintal);
      const priceEffect = Math.round((current.marketPricePerQuintal - prev.marketPricePerQuintal) * prev.yieldQuintalsPerAcre * current.areaAcres);
      const irrLabourEffect = Math.round(-( (current.irrigationCost + current.labourCost) - (prev.irrigationCost + prev.labourCost) ) * current.areaAcres);
      
      // Fertilizer & inputs gets the exact mathematical remainder to ensure final sum reconciles with profit change exactly!
      const fertInputsEffect = netDiff - (yieldEffect + priceEffect + irrLabourEffect); 

      const factors = [
        { label: currentLang === "te" ? "దిగుబడి మార్పు" : "Yield improvement", value: yieldEffect },
        { label: currentLang === "te" ? "మండి ధర వ్యత్యాసం" : "Market price change", value: priceEffect },
        { label: currentLang === "te" ? "ఎరువులు/విత్తనాల వ్యయం" : "Fertilizer & inputs cost", value: fertInputsEffect },
        { label: currentLang === "te" ? "నీరు/కార్మికుల వ్యయం" : "Irrigation & labour cost", value: irrLabourEffect }
      ];

      factors.forEach(f => {
        const div = document.createElement("div");
        div.style.display = "flex";
        div.style.justifyContent = "space-between";
        div.style.padding = "6px 0";
        div.style.borderBottom = "1px solid rgba(200, 200, 200, 0.08)";
        
        const sign = f.value >= 0 ? "+" : "−";
        const color = f.value >= 0 ? "#10b981" : "#ef4444";
        div.innerHTML = `<span>${f.label}</span><span style="font-weight:600; color:${color}">${sign}₹${Math.abs(f.value).toLocaleString("en-IN")}</span>`;
        factorsContainer.appendChild(div);
      });

      const totalDiv = document.createElement("div");
      totalDiv.style.display = "flex";
      totalDiv.style.justifyContent = "space-between";
      totalDiv.style.padding = "10px 0 0 0";
      totalDiv.style.marginTop = "8px";
      totalDiv.style.borderTop = "1px solid var(--border-color)";
      totalDiv.style.fontWeight = "700";

      const sign = netDiff >= 0 ? "+" : "−";
      const color = netDiff >= 0 ? "#10b981" : "#ef4444";
      totalDiv.innerHTML = `<span>${currentLang === "te" ? "నికర మార్పు" : "Net improvement"}</span><span style="color:${color}">${sign}₹${Math.abs(netDiff).toLocaleString("en-IN")}</span>`;
      factorsContainer.appendChild(totalDiv);
    } else {
      factorsContainer.innerHTML = `<div style="text-align:center; padding:24px 12px; color:var(--text-muted);">${currentLang === "te" ? "మార్పును లెక్కించడానికి తగినంత చారిత్రక డేటా లేదు." : "Not enough historical data to calculate the change."}</div>`;
    }
  }
}

function toggleAnalyticsState() {
  const fallbackBox = document.getElementById("analyticsFallbackBox");
  const chartsBox = document.getElementById("analyticsChartsBox");

  const analyticsHeader = document.querySelector("#panel-analytics .panel-header h2");
  const analyticsSubtitle = document.querySelector("#panel-analytics .panel-header p");

  if (currentLang === "te") {
    if (analyticsHeader) analyticsHeader.textContent = "వ్యవసాయ చారిత్రక విశ్లేషణలు";
    if (analyticsSubtitle) analyticsSubtitle.textContent = "వర్షపాత కొలమానాలు, కాలానుగుణ నికర లాభాలు మరియు పంట దిగుబడి చారిత్రక పోకడలను దృశ్యమానం చేయండి.";
  } else {
    if (analyticsHeader) analyticsHeader.textContent = "Farm Historical Analytics";
    if (analyticsSubtitle) analyticsSubtitle.textContent = "Visualize rainfall metrics, seasonal net profits, and crop yields historical trends.";
  }

  if (registeredFarmer) {
    if (fallbackBox) fallbackBox.style.display = "none";
    if (chartsBox) {
      chartsBox.style.display = "block";
      initAnalyticsFilters();
      renderDynamicDashboard();
      detectAnalyticsLocation();
    }
  } else {
    if (fallbackBox) {
      fallbackBox.style.display = "flex";
      const heading = fallbackBox.querySelector("h3");
      const description = fallbackBox.querySelector("p");
      if (heading) heading.textContent = currentLang === "te" ? "విశ్లేషణలు అందుబాటులో లేవు" : "Analytics unavailable";
      if (description) description.textContent = currentLang === "te"
        ? "ప్రత్యక్ష వాతావరణం మరియు వ్యక్తిగతీకరించిన వ్యవసాయ-ప్రమాద స్కోర్‌ను చూడటానికి మీ వ్యవసాయ క్షేత్రాన్ని నమోదు చేయండి."
        : "Register your farm to see live weather and a personalised farm-risk score.";
    }
    if (chartsBox) chartsBox.style.display = "none";
  }
}

async function detectAnalyticsLocation() {
  if (analyticsLocationDetected) return;

  const displayEl = document.getElementById("analytics-location-display");
  if (!displayEl) return;

  const isTe = currentLang === "te";

  // 1. Prioritize registered farmer profile location (typed by user, 100% accurate)
  if (registeredFarmer && registeredFarmer.location) {
    analyticsLocationDetected = true;
    const locName = registeredFarmer.location;
    displayEl.textContent = `📍 ${isTe ? "స్థానం" : "Location"}: ${locName}`;
    displayEl.style.color = "#10b981";
    displayEl.style.background = "rgba(16, 185, 129, 0.1)";
    updateAnalyticsLocationValue(locName);
    return;
  }

  // 2. Fallback to browser/device geolocation if not logged in
  displayEl.textContent = isTe ? "📍 స్థానం: స్థానాన్ని గుర్తిస్తోంది..." : "📍 Location: Detecting location...";
  displayEl.style.color = "#3b82f6";
  displayEl.style.background = "rgba(59, 130, 246, 0.1)";

  if (!navigator.geolocation) {
    const fallbackText = isTe ? "📍 స్థానం: మద్దతు లేదు (నెల్లూరు, ఆంధ్రప్రదేశ్)" : "📍 Location: Geolocation Not Supported (Fallback: Nellore, Andhra Pradesh)";
    displayEl.textContent = fallbackText;
    displayEl.style.color = "#ef4444";
    displayEl.style.background = "rgba(239, 68, 68, 0.1)";
    applyAnalyticsLocationFallback();
    return;
  }

  navigator.geolocation.getCurrentPosition(
    async (position) => {
      analyticsLocationDetected = true;
      const lat = position.coords.latitude;
      const lon = position.coords.longitude;
      const geoResult = await reverseGeocode(lat, lon);
      
      let locName = "Nellore, Andhra Pradesh";
      if (geoResult) {
        const place = geoResult.district || geoResult.village || "Nellore";
        locName = `${place}, ${geoResult.state}`;
      }
      
      displayEl.textContent = `📍 ${isTe ? "స్థానం" : "Location"}: ${locName}`;
      displayEl.style.color = "#10b981";
      displayEl.style.background = "rgba(16, 185, 129, 0.1)";
      
      updateAnalyticsLocationValue(locName);
    },
    (error) => {
      console.log("Analytics location access denied/failed:", error);
      analyticsLocationDetected = true;
      let errorMsg = isTe ? "అనుమతి నిరాకరించబడింది" : "Permission Denied";
      if (error.code === error.TIMEOUT) errorMsg = isTe ? "సమయం ముగిసింది" : "Timeout";
      else if (error.code === error.POSITION_UNAVAILABLE) errorMsg = isTe ? "స్థానం అందుబాటులో లేదు" : "Position Unavailable";
      
      let fallbackLoc = "Nellore, Andhra Pradesh";
      displayEl.textContent = `📍 ${isTe ? "స్థానం" : "Location"}: ${fallbackLoc} (${errorMsg})`;
      displayEl.style.color = "#ef4444";
      displayEl.style.background = "rgba(239, 68, 68, 0.1)";
      
      updateAnalyticsLocationValue(fallbackLoc);
    },
    { timeout: 8000 }
  );
}

function updateAnalyticsLocationValue(locName) {
  let shortLoc = locName.split(",")[0].trim();
  const locationSelect = document.getElementById("filter-location");
  if (locationSelect) {
    let found = Array.from(locationSelect.options).find(opt => opt.value.toLowerCase() === shortLoc.toLowerCase());
    if (!found) {
      const opt = document.createElement("option");
      opt.value = shortLoc;
      opt.textContent = shortLoc;
      locationSelect.appendChild(opt);
      locationSelect.value = shortLoc;
    } else {
      locationSelect.value = found.value;
    }
    renderDynamicDashboard();
  }
}

function applyAnalyticsLocationFallback() {
  let fallbackLoc = "Nellore, Andhra Pradesh";
  if (registeredFarmer && registeredFarmer.location) {
    fallbackLoc = registeredFarmer.location;
  }
  updateAnalyticsLocationValue(fallbackLoc);
}

// ---------- SOS HELP WIDGET TRIGGER ----------
const sosModal = document.getElementById("sosEmergencyModal");

document.getElementById("emergencyBtn").addEventListener("click", () => {
  sosModal.style.display = "flex";
  
  const lat = registeredFarmer ? registeredFarmer.latitude : (detectedLat || 14.4426);
  const lon = registeredFarmer ? registeredFarmer.longitude : (detectedLon || 79.9865);
  const loc = registeredFarmer ? registeredFarmer.location : "Andhra Pradesh";
  
  document.getElementById("sos-location-text").textContent = loc;
  document.getElementById("sos-lat-text").textContent = parseFloat(lat).toFixed(4);
  document.getElementById("sos-lon-text").textContent = parseFloat(lon).toFixed(4);
});

document.getElementById("closeSosBtn").addEventListener("click", () => {
  sosModal.style.display = "none";
});

sosModal.addEventListener("click", (e) => {
  if (e.target === sosModal) {
    sosModal.style.display = "none";
  }
});

document.getElementById("sendSosBroadcastBtn").addEventListener("click", async () => {
  const phoneVal = registeredFarmer ? registeredFarmer.phone : "";
  if (!phoneVal) {
    alert(currentLang === "te" ? "SOS పంపడానికి దయచేసి ముందుగా లాగిన్ అవ్వండి." : "Please log in with your farmer account before sending an SOS broadcast.");
    return;
  }
  const eventVal = document.getElementById("sos-emergency-type").value;
  const lat = registeredFarmer ? registeredFarmer.latitude : (detectedLat || 14.4426);
  const lon = registeredFarmer ? registeredFarmer.longitude : (detectedLon || 79.9865);
  const loc = registeredFarmer ? registeredFarmer.location : "Andhra Pradesh";
  
  try {
    const res = await fetch(`${BACKEND_URL}/api/sos/broadcast`, {
      method: "POST",
      headers: getFarmerAuthHeaders(),
      body: JSON.stringify({
        phone: phoneVal,
        event_type: eventVal,
        latitude: lat,
        longitude: lon,
        location: loc
      })
    });
    const respData = await res.json().catch(() => ({}));
    if (res.ok) {
      alert(`🚨 SOS Broadcast sent for ${phoneVal} (Lat ${parseFloat(lat).toFixed(4)}, Lon ${parseFloat(lon).toFixed(4)}).${respData.officer_notified ? " Extension officer notified." : ""}`);
      sosModal.style.display = "none";
    } else {
      alert(respData.error || "Error broadcasting SOS signal to server.");
    }
  } catch (err) {
    alert("Connection failure: " + err.message);
  }
});

document.getElementById("callFarmerSosBtn").addEventListener("click", async () => {
  const phoneVal = registeredFarmer ? registeredFarmer.phone : "";
  if (!phoneVal) {
    alert(currentLang === "te" ? "దయచేసి ముందుగా లాగిన్ అవ్వండి." : "Please log in with your farmer account first.");
    return;
  }
  
  try {
    const res = await fetch(`${BACKEND_URL}/api/sos/call-farmer`, {
      method: "POST",
      headers: getFarmerAuthHeaders(),
      body: JSON.stringify({ phone: phoneVal })
    });
    
    if (res.ok) {
      const data = await res.json();
      sosModal.style.display = "none";
      
      if (data.status === "demo") {
        alert("ℹ️ Twilio credentials missing. Triggering interactive SOS Emergency call simulation in your dashboard instead!");
        simulatorMode = "sos";
        switchTab("ivr");
        setTimeout(() => {
          document.getElementById("dialCallBtn").click();
        }, 300);
      } else {
        alert("✅ Outbound voice call initiated successfully! The system has dialed your phone.");
      }
    } else {
      const errData = await res.json().catch(() => ({}));
      alert(errData.error || "Error initiating outbound call from server.");
    }
  } catch (err) {
    alert("Connection failure: " + err.message);
  }
});

document.getElementById("triggerEmergencyBtn").addEventListener("click", () => {
  document.getElementById("emergencyBtn").click();
});

document.getElementById("signOutBtn").addEventListener("click", () => {
  const confirmMsg = currentLang === "te" 
    ? "మీరు ఖచ్చితంగా నిష్క్రమించాలనుకుంటున్నారా?" 
    : "Are you sure you want to sign out from A Multi-Factor Decision Support Framework for Optimizing Crop Selection and Farm Productivity?";
  if (confirm(confirmMsg)) {
    localStorage.removeItem("krushakseva_phone");
    localStorage.removeItem("krushakseva_profile");
    localStorage.removeItem("krushakseva_farmer_token");
    farmerSessionToken = "";
    registeredFarmer = null;
    resetChecklist();
    
    // Clear inputs in the login box
    const phoneInput = document.getElementById("auth-phone-input");
    if (phoneInput) phoneInput.value = "";
    
    // Hide registration form if open
    document.getElementById("farmerRegistrationForm").style.display = "none";
    
    // Reset logo/badge values
    document.getElementById("badge-name").textContent = currentLang === "te" ? "రైతు" : "Farmer";
    document.getElementById("badge-phone").textContent = currentLang === "te" ? "నమోదు కాలేదు" : "Unregistered";
    
    // Display the login portal card again
    document.getElementById("auth-portal-box").style.display = "flex";
    
    // Toggle sign out button
    toggleSignOutButton();
    
    // Redirect to landing
    switchTab("landing");
    
    // Scroll to login card
    document.getElementById("register-section").scrollIntoView({ behavior: "smooth" });
    
    const successMsg = currentLang === "te" 
      ? "మీరు విజయవంతంగా నిష్క్రమించారు." 
      : "You have signed out successfully.";
    alert(successMsg);
  }
});

// ---------- ASK KISAN ALERT BILINGUAL VOICE ASSISTANT & DASHBOARD NAV ----------
let chatSpeakEnabled = false;
let activeSpeechRecognition = null;

function setVoiceAssistantStatus(message, color = "var(--primary)") {
  const dashStatus = document.getElementById("askKisanAlertStatus");
  const chatStatus = document.getElementById("chatVoiceStatus");
  if (dashStatus) {
    if (message) {
      dashStatus.style.display = "block";
      dashStatus.style.color = color;
      dashStatus.textContent = message;
    } else {
      dashStatus.style.display = "none";
    }
  }
  if (chatStatus) {
    if (message) {
      chatStatus.style.display = "block";
      chatStatus.style.color = color;
      chatStatus.textContent = message;
    } else {
      chatStatus.style.display = "none";
    }
  }
}

let activeTtsAudio = null;
let activeTtsRequestId = 0;
let latestChatSpokenText = "";

function detectClientTtsLanguage(text, preferred = "") {
  const raw = String(text || "");
  if (/[\u0C00-\u0C7F]/.test(raw)) return "te";
  const pref = String(preferred || "").trim().toLowerCase();
  if (pref === "te" || pref === "en") return pref;
  return currentLang === "te" ? "te" : "en";
}

function preprocessClientTtsText(text, targetLang = "en") {
  let cleaned = String(text || "")
    .replace(/[\u0C66-\u0C6F]/g, (ch) => String(ch.charCodeAt(0) - 0x0C66))
    .replace(/\[Source:\s*([^\]]+)\]/gi, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/[\*_`#>|•]+/g, " ");
  if (targetLang === "te") {
    cleaned = cleaned
      .replace(/₹/g, " రూపాయలు ")
      .replace(/(\d+(?:\.\d+)?)\s*%/g, "$1 శాతం")
      .replace(/(\d+(?:\.\d+)?)\s*°\s*[cC]|℃/g, "$1 డిగ్రీల సెల్సియస్")
      .replace(/\bpH\b/gi, " పి హెచ్ ")
      .replace(/(\d+(?:\.\d+)?)\s*mm\b/gi, "$1 మిల్లీమీటర్లు")
      .replace(/(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)/g, "$1 నుండి $2");
  } else {
    cleaned = cleaned
      .replace(/₹/g, " rupees ")
      .replace(/(\d+(?:\.\d+)?)\s*%/g, "$1 percent")
      .replace(/(\d+(?:\.\d+)?)\s*°\s*[cC]|℃/g, "$1 degrees Celsius")
      .replace(/(\d+(?:\.\d+)?)\s*[-–]\s*(\d+(?:\.\d+)?)/g, "$1 to $2");
  }
  return cleaned.replace(/\s+/g, " ").trim();
}

function chunkClientTtsText(text, maxChars = 220) {
  if (!text) return [];
  if (text.length <= maxChars) return [text];
  const sentences = text.split(/(?<=[।.!?;\n])\s+/);
  const chunks = [];
  let cur = "";
  for (const sRaw of sentences) {
    const s = sRaw.trim();
    if (!s) continue;
    if (cur.length + s.length + 1 <= maxChars) {
      cur = `${cur} ${s}`.trim();
    } else {
      if (cur) chunks.push(cur);
      if (s.length <= maxChars) {
        cur = s;
      } else {
        for (const w of s.split(/\s+/)) {
          if (cur.length + w.length + 1 <= maxChars) cur = `${cur} ${w}`.trim();
          else { if (cur) chunks.push(cur); cur = w; }
        }
      }
    }
  }
  if (cur) chunks.push(cur);
  return chunks;
}

function findGenuineBrowserVoice(targetLang) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) return null;
  const voices = window.speechSynthesis.getVoices() || [];
  if (!voices.length) return null;
  if (targetLang === "te") {
    return voices.find(v => /^te(-|_|$)/i.test(String(v.lang || "").trim())) || null;
  }
  return (
    voices.find(v => /^en-in$/i.test(String(v.lang || "").trim())) ||
    voices.find(v => /^en(-|_|$)/i.test(String(v.lang || "").trim())) ||
    null
  );
}

function stopAllKisanAudio() {
  activeTtsRequestId++;
  if (activeTtsAudio) {
    try {
      activeTtsAudio.pause();
      activeTtsAudio.currentTime = 0;
    } catch (_) {}
    activeTtsAudio = null;
  }
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    try { window.speechSynthesis.cancel(); } catch (_) {}
  }
  const stopBtn = document.getElementById("chatStopTtsBtn");
  if (stopBtn) stopBtn.style.display = "none";
}

function setTtsUiState(statusEl, message, color = "var(--text-muted)", showStop = false) {
  if (statusEl) {
    statusEl.style.display = message ? "inline" : "none";
    statusEl.style.color = color;
    statusEl.textContent = message;
  }
  const chatBar = document.getElementById("chatTtsControlsBar");
  const chatStop = document.getElementById("chatStopTtsBtn");
  if (chatBar && (!statusEl || statusEl.id === "chatTtsStatusText")) {
    chatBar.style.display = "flex";
  }
  if (chatStop && (!statusEl || statusEl.id === "chatTtsStatusText")) {
    chatStop.style.display = showStop ? "inline-flex" : "none";
  }
}

async function playKisanTTS(text, { lang = "auto", statusEl = null, playAgainBtn = null } = {}) {
  const reqId = ++activeTtsRequestId;
  stopAllKisanAudio();
  activeTtsRequestId = reqId;

  const targetLang = detectClientTtsLanguage(text, lang);
  const spoken = preprocessClientTtsText(text, targetLang);
  if (!spoken) return;

  const isTeOut = targetLang === "te";
  setTtsUiState(
    statusEl,
    isTeOut ? "తెలుగు వాయిస్ ఆడియో సిద్ధమవుతోంది..." : "Loading voice audio...",
    "var(--primary)",
    true
  );

  // Use genuine backend gTTS FIRST for Telugu (prevents English-only browser voices from reading only numbers)
  let backendFailed = false;
  try {
    const controller = new AbortController();
    const tid = setTimeout(() => controller.abort(), 12000);
    const resp = await fetch(`${BACKEND_URL}/api/tts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: spoken, lang: targetLang }),
      signal: controller.signal,
    });
    clearTimeout(tid);
    if (reqId !== activeTtsRequestId) return;
    if (resp.ok) {
      const data = await resp.json();
      if (data && data.audio_url) {
        const audio = new Audio(data.audio_url);
        activeTtsAudio = audio;
        setTtsUiState(
          statusEl,
          isTeOut ? "తెలుగు వాయిస్ వినిపిస్తోంది..." : "Speaking...",
          "var(--primary)",
          true
        );
        audio.onended = () => {
          if (reqId !== activeTtsRequestId) return;
          activeTtsAudio = null;
          setTtsUiState(
            statusEl,
            isTeOut ? "పూర్తయింది — మళ్లీ వినడానికి Play Again నొక్కండి." : "Finished — click Play Again to replay.",
            "var(--text-muted)",
            false
          );
          if (playAgainBtn) playAgainBtn.disabled = false;
        };
        audio.onerror = () => {
          if (reqId !== activeTtsRequestId) return;
          activeTtsAudio = null;
          speakWithVerifiedBrowserVoice(spoken, targetLang, reqId, statusEl);
        };
        await audio.play();
        return;
      }
      backendFailed = true;
    } else {
      backendFailed = true;
    }
  } catch (err) {
    backendFailed = true;
    console.warn("Backend /api/tts unavailable, checking genuine browser voice:", err);
  }

  if (reqId !== activeTtsRequestId) return;
  if (backendFailed) {
    speakWithVerifiedBrowserVoice(spoken, targetLang, reqId, statusEl);
  }
}

function speakWithVerifiedBrowserVoice(spokenText, targetLang, reqId, statusEl) {
  const isTeOut = targetLang === "te";
  const genuineVoice = findGenuineBrowserVoice(targetLang);

  // CRITICAL: NEVER send Telugu script into a non-Telugu English voice (which skips Telugu words & reads only numbers)
  if (!genuineVoice && isTeOut) {
    setTtsUiState(
      statusEl,
      "తెలుగు వాయిస్ ఆడియో తాత్కాలికంగా అందుబాటులో లేదు — పై తెలుగు సమాధానాన్ని చదవండి (Play Again తో మళ్లీ ప్రయత్నించండి).",
      "#d97706",
      false
    );
    return;
  }

  if (typeof window === "undefined" || !("speechSynthesis" in window)) {
    setTtsUiState(
      statusEl,
      isTeOut ? "వాయిస్ ప్లేబ్యాక్ సపోర్ట్ లేదు — టెక్స్ట్ సమాధానం అందుబాటులో ఉంది." : "Speech playback unsupported — text response shown.",
      "#d97706",
      false
    );
    return;
  }

  const chunks = chunkClientTtsText(spokenText, 200);
  let idx = 0;
  setTtsUiState(
    statusEl,
    isTeOut ? "తెలుగు బ్రౌజర్ వాయిస్ వినిపిస్తోంది..." : "Speaking...",
    "var(--primary)",
    true
  );

  const speakNext = () => {
    if (reqId !== activeTtsRequestId) return;
    if (idx >= chunks.length) {
      setTtsUiState(
        statusEl,
        isTeOut ? "పూర్తయింది — మళ్లీ వినడానికి Play Again నొక్కండి." : "Finished — click Play Again to replay.",
        "var(--text-muted)",
        false
      );
      return;
    }
    const utt = new SpeechSynthesisUtterance(chunks[idx++]);
    utt.lang = isTeOut ? "te-IN" : "en-IN";
    if (genuineVoice) utt.voice = genuineVoice;
    utt.rate = 0.96;
    utt.onend = speakNext;
    utt.onerror = () => {
      if (reqId !== activeTtsRequestId) return;
      setTtsUiState(
        statusEl,
        isTeOut ? "ఆడియో ప్లేబ్యాక్ లోపం — టెక్స్ట్ సమాధానం చదవండి లేదా Play Again నొక్కండి." : "Playback error — text response shown; try Play Again.",
        "#ef4444",
        false
      );
    };
    window.speechSynthesis.speak(utt);
  };
  speakNext();
}

function speakKisanAlertReply(text) {
  if (!text) return;
  latestChatSpokenText = String(text);
  const langSelect = document.getElementById("chatVoiceLangSelect");
  const pref = langSelect ? langSelect.value : "auto";
  const statusEl = document.getElementById("chatTtsStatusText");
  const playBtn = document.getElementById("chatPlayAgainBtn");
  playKisanTTS(latestChatSpokenText, { lang: pref, statusEl, playAgainBtn: playBtn });
}

function updateChatSpeakButtonUI() {
  const speakBtn = document.getElementById("chatSpeakToggleBtn");
  if (!speakBtn) return;
  speakBtn.setAttribute("aria-pressed", chatSpeakEnabled ? "true" : "false");
  speakBtn.innerHTML = chatSpeakEnabled
    ? '<i class="fa-solid fa-volume-high"></i>'
    : '<i class="fa-solid fa-volume-xmark"></i>';
}

let activeVoiceSession = null;

function isIncompleteSingleWordVoiceFragment(text) {
  const tokens = (text || "").trim().split(/\s+/).filter(Boolean);
  if (tokens.length !== 1) return false;
  const w = tokens[0].toLowerCase().replace(/[?.!,]/g, "");
  return new Set([
    "when", "what", "where", "why", "how", "which", "who", "can", "should", "tell", "is",
    "ఎప్పుడు", "ఏది", "ఎలా", "ఎక్కడ", "ఎందుకు"
  ]).has(w);
}

async function startChatWhisperFallbackRecorder({ askBtn, micBtn, chatWindowEl, chatInputEl, sendBtn }) {
  if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === "undefined") {
    if (chatWindowEl) chatWindowEl.style.display = "flex";
    chatInputEl?.focus();
    setVoiceAssistantStatus(
      currentLang === "te"
        ? "ఈ బ్రౌజర్‌లో వాయిస్ ఇన్‌పుట్ సపోర్ట్ లేదు — తెలుగు లేదా ఇంగ్లీష్‌లో టైప్ చేయండి."
        : "Browser microphone input unavailable — type your question below in Telugu or English.",
      "#d97706"
    );
    return;
  }

  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const chunks = [];
    const recorder = new MediaRecorder(stream);
    let stopped = false;

    const cleanup = () => {
      try { stream.getTracks().forEach(t => t.stop()); } catch (_) {}
      activeVoiceSession = null;
      askBtn?.classList.remove("listening");
      micBtn?.classList.remove("listening");
    };

    const stopAndTranscribe = () => {
      if (stopped) return;
      stopped = true;
      try { if (recorder.state !== "inactive") recorder.stop(); } catch (_) {}
    };

    recorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) chunks.push(e.data);
    };

    recorder.onstop = async () => {
      cleanup();
      if (!chunks.length) {
        setVoiceAssistantStatus(
          currentLang === "te" ? "ఆడియో నమోదు కాలేదు — దయచేసి టైప్ చేయండి." : "No audio recorded — please type your question.",
          "#d97706"
        );
        return;
      }
      setVoiceAssistantStatus(
        currentLang === "te" ? "వాయిస్‌ను టెక్స్ట్‌గా మారుస్తున్నాను..." : "Transcribing your voice question...",
        "#065f46"
      );
      try {
        const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
        const fd = new FormData();
        fd.append("audio", blob, "chat_voice.webm");
        fd.append("lang", currentLang);
        const resp = await fetch(`${BACKEND_URL}/api/asr`, { method: "POST", body: fd });
        const res = await resp.json();
        const transcript = (res?.transcript || "").trim();
        if (!transcript) {
          if (chatWindowEl) chatWindowEl.style.display = "flex";
          chatInputEl?.focus();
          setVoiceAssistantStatus(
            currentLang === "te" ? "మాట స్పష్టంగా వినిపించలేదు — దయచేసి టైప్ చేయండి." : "Could not hear clearly — please type your question.",
            "#d97706"
          );
          return;
        }
        setVoiceAssistantStatus("");
        if (chatWindowEl) chatWindowEl.style.display = "flex";
        if (chatInputEl) chatInputEl.value = transcript;
        if (sendBtn && chatInputEl?.value.trim()) sendBtn.click();
      } catch (_) {
        if (chatWindowEl) chatWindowEl.style.display = "flex";
        setVoiceAssistantStatus(
          currentLang === "te" ? "వాయిస్ అనువాదం విఫలమైంది — దయచేసి టైప్ చేయండి." : "Voice transcription failed — please type in chat.",
          "#ef4444"
        );
      }
    };

    const maxTimer = setTimeout(stopAndTranscribe, 12000);
    activeVoiceSession = {
      stopNow: () => {
        clearTimeout(maxTimer);
        stopAndTranscribe();
      }
    };
    askBtn?.classList.add("listening");
    micBtn?.classList.add("listening");
    if (chatWindowEl) chatWindowEl.style.display = "flex";
    setVoiceAssistantStatus(
      currentLang === "te"
        ? "రికార్డింగ్ అవుతోంది... మాట్లాడిన తర్వాత మళ్లీ మైక్ నొక్కండి."
        : "Recording voice... speak your full question, then tap mic to send.",
      "#065f46"
    );
    recorder.start();
  } catch (err) {
    if (chatWindowEl) chatWindowEl.style.display = "flex";
    chatInputEl?.focus();
    setVoiceAssistantStatus(
      currentLang === "te"
        ? `మైక్ అనుమతి లేదు (${err?.name || "permission"}) — దయచేసి టైప్ చేయండి.`
        : `Mic unavailable (${err?.name || "permission"}) — please type in chat.`,
      "#ef4444"
    );
  }
}

function startKisanVoiceQuery({ autoEnableTts = false } = {}) {
  const askBtn = document.getElementById("askKisanAlertBtn");
  const micBtn = document.getElementById("chatMicBtn");
  const chatWindowEl = document.getElementById("chatWindow");
  const chatInputEl = document.getElementById("chatInputText");
  const sendBtn = document.getElementById("sendChatBtn");

  if (autoEnableTts) {
    chatSpeakEnabled = true;
    updateChatSpeakButtonUI();
  }

  if (activeVoiceSession) {
    activeVoiceSession.stopNow();
    return;
  }

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    startChatWhisperFallbackRecorder({ askBtn, micBtn, chatWindowEl, chatInputEl, sendBtn });
    return;
  }

  const recognition = new SpeechRec();
  recognition.lang = currentLang === "te" ? "te-IN" : "en-IN";
  recognition.continuous = true;
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;

  let finalTranscript = "";
  let latestCombined = "";
  let silenceTimer = null;
  let manualStopped = false;
  let finalized = false;

  const cleanupUi = () => {
    clearTimeout(silenceTimer);
    activeVoiceSession = null;
    activeSpeechRecognition = null;
    askBtn?.classList.remove("listening");
    micBtn?.classList.remove("listening");
  };

  const commitTranscript = ({ allowPartial = false } = {}) => {
    if (finalized) return;
    finalized = true;
    cleanupUi();
    try { recognition.stop(); } catch (_) {}

    const transcript = (finalTranscript || latestCombined || "").trim();
    if (!transcript) {
      if (chatWindowEl) chatWindowEl.style.display = "flex";
      chatInputEl?.focus();
      setVoiceAssistantStatus(
        currentLang === "te" ? "మాట స్పష్టంగా వినిపించలేదు — మళ్లీ ప్రయత్నించండి లేదా టైప్ చేయండి." : "Could not hear clearly — try again or type your question.",
        "#d97706"
      );
      return;
    }
    if (!allowPartial && isIncompleteSingleWordVoiceFragment(transcript)) {
      if (chatWindowEl) chatWindowEl.style.display = "flex";
      if (chatInputEl) {
        chatInputEl.value = `${transcript} `;
        chatInputEl.focus();
      }
      setVoiceAssistantStatus(
        currentLang === "te"
          ? `'${transcript}' ఒక్క పదమే వినబడింది — దయచేసి పూర్తి ప్రశ్న టైప్ చేసి పంపండి లేదా మళ్లీ మైక్ నొక్కండి.`
          : `Voice paused after 1 word ('${transcript}') — finish typing or tap mic to speak your full question.`,
        "#d97706"
      );
      return;
    }
    setVoiceAssistantStatus("");
    if (chatWindowEl) chatWindowEl.style.display = "flex";
    if (chatInputEl) chatInputEl.value = transcript;
    if (sendBtn && chatInputEl?.value.trim()) {
      sendBtn.click();
    }
  };

  activeSpeechRecognition = recognition;
  activeVoiceSession = {
    stopNow: () => {
      manualStopped = true;
      commitTranscript({ allowPartial: true });
    }
  };

  askBtn?.classList.add("listening");
  micBtn?.classList.add("listening");
  if (chatWindowEl) chatWindowEl.style.display = "flex";
  setVoiceAssistantStatus(
    currentLang === "te"
      ? "వింటున్నాను (తెలుగు / English)... పూర్తి ప్రశ్న అడిగి 2 సెకన్లు ఆగండి."
      : "Listening (Telugu / English)... Ask your full question, then pause 2s.",
    "#065f46"
  );

  recognition.onresult = (event) => {
    let f = "";
    let intr = "";
    for (let i = 0; i < (event?.results?.length || 0); i++) {
      const res = event.results[i];
      if (!res?.[0]) continue;
      if (res.isFinal) f += `${res[0].transcript} `;
      else intr += `${res[0].transcript} `;
    }
    finalTranscript = f.trim();
    latestCombined = `${f}${intr}`.trim();
    if (chatInputEl && latestCombined) {
      chatInputEl.value = latestCombined;
    }
    if (latestCombined) {
      setVoiceAssistantStatus(
        currentLang === "te"
          ? `విన్నది: "${latestCombined}" (పూర్తయ్యాక మైక్ నొక్కండి లేదా 2సె. ఆగండి)`
          : `Heard: "${latestCombined}" (tap mic to send or pause 2s)`,
        "#065f46"
      );
      clearTimeout(silenceTimer);
      silenceTimer = setTimeout(() => commitTranscript({ allowPartial: false }), 2000);
    }
  };

  recognition.onerror = (event) => {
    const errType = event?.error || "error";
    if (errType === "aborted" && (manualStopped || finalized)) return;
    cleanupUi();
    if (errType === "network" || errType === "service-not-allowed" || errType === "not-supported") {
      startChatWhisperFallbackRecorder({ askBtn, micBtn, chatWindowEl, chatInputEl, sendBtn });
      return;
    }
    if (chatWindowEl) chatWindowEl.style.display = "flex";
    chatInputEl?.focus();
    setVoiceAssistantStatus(
      currentLang === "te"
        ? `మైక్ లోపం (${errType}) — దయచేసి చాట్‌లో టైప్ చేయండి.`
        : `Mic unavailable (${errType}) — please type your question in chat.`,
      "#ef4444"
    );
  };

  recognition.onend = () => {
    if (!finalized) {
      commitTranscript({ allowPartial: manualStopped });
    }
  };

  try {
    recognition.start();
  } catch (err) {
    cleanupUi();
    startChatWhisperFallbackRecorder({ askBtn, micBtn, chatWindowEl, chatInputEl, sendBtn });
  }
}

document.getElementById("askKisanAlertBtn")?.addEventListener("click", () => {
  startKisanVoiceQuery({ autoEnableTts: true });
});

document.getElementById("chatMicBtn")?.addEventListener("click", () => {
  startKisanVoiceQuery({ autoEnableTts: chatSpeakEnabled });
});

document.getElementById("chatSpeakToggleBtn")?.addEventListener("click", () => {
  chatSpeakEnabled = !chatSpeakEnabled;
  if (!chatSpeakEnabled) {
    stopAllKisanAudio();
  } else if (latestChatSpokenText) {
    speakKisanAlertReply(latestChatSpokenText);
  }
  updateChatSpeakButtonUI();
});

document.getElementById("chatPlayAgainBtn")?.addEventListener("click", () => {
  const txt = latestChatSpokenText || document.getElementById("chat-welcome-msg")?.textContent || "";
  if (txt) speakKisanAlertReply(txt);
});

document.getElementById("chatStopTtsBtn")?.addEventListener("click", () => {
  stopAllKisanAudio();
  const statusEl = document.getElementById("chatTtsStatusText");
  setTtsUiState(statusEl, currentLang === "te" ? "ఆడియో నిలిపివేయబడింది." : "Audio stopped.", "var(--text-muted)", false);
});

document.getElementById("dashGoToMandiBtn")?.addEventListener("click", () => {
  if (typeof switchTab === "function") switchTab("market");
});

// ---------- INITIAL INITIALIZATION ON PAGE LOAD ----------
window.addEventListener("DOMContentLoaded", async () => {
  updateLanguageUI();
  toggleAnalyticsState();
  loadPublicConfig();
  refreshVitAvailabilityBanner();

  // 1. Restore active session & authoritative SQLite profile/token first
  try {
    const savedPhone = localStorage.getItem("krushakseva_phone");
    const savedProfile = localStorage.getItem("krushakseva_profile");
    if (savedPhone && savedProfile) {
      registeredFarmer = JSON.parse(savedProfile);
      document.getElementById("auth-portal-box").style.display = "none";
      document.getElementById("farmerRegistrationForm").style.display = "none";
      try {
        const refreshRes = await fetch(`${BACKEND_URL}/api/farmer-profile/${normalizePhone(savedPhone)}`);
        if (refreshRes.ok) {
          const refreshed = await refreshRes.json();
          saveLocalProfile(refreshed);
        }
      } catch (refreshErr) {
        console.warn("Profile refresh skipped:", refreshErr);
      }
      updateDashboardWithProfile(registeredFarmer);
      await loadAuthoritativeFarmerContext();
      switchTab("dashboard");
    } else {
      loadAuthoritativeFarmerContext();
    }
  } catch (e) {
    console.log("Auto-login error on reload:", e);
  }

  // 2. Auto-detect GPS after profile restore so missing/unknown location persists cleanly to SQLite
  autoDetectGpsLocation({ target: "both", persistIfLoggedIn: true });

  // Bind Extension Services search inputs
  const schemeSearchInput = document.getElementById("scheme-search-input");
  const centerSearchInput = document.getElementById("center-search-input");
  if (schemeSearchInput) {
    schemeSearchInput.addEventListener("input", () => renderExtensionServices());
  }
  if (centerSearchInput) {
    centerSearchInput.addEventListener("input", () => renderExtensionServices());
  }
  // Immediate load of dynamic extension services
  renderExtensionServices();
});

const EXTENSION_SCHEMES = [
  {
    id: "pm_kisan",
    title: {
      en: "PM Kisan Samman Nidhi",
      te: "పీఎం కిసాన్ సమ్మాన్ నిధి"
    },
    benefits: {
      en: "₹6,000 per year in 3 equal installments.",
      te: "ఏడాదికి ₹6,000 చొప్పున 3 విడతలలో లభిస్తుంది."
    },
    eligibility: {
      en: "Small and marginal landholder farmer families.",
      te: "చిన్న మరియు సన్నకారు భూస్వామ్య రైతు కుటుంబాలు."
    },
    documents: {
      en: "Aadhaar Card, Land Registry (Pattadar Passbook), Bank Account details.",
      te: "ఆధార్ కార్డు, పట్టాదార్ పాస్ పుస్తకం, బ్యాంక్ ఖాతా వివరాలు."
    },
    last_date: {
      en: "Deadline: Check current official notification",
      te: "చివరి తేదీ: ప్రస్తుత అధికారిక నోటిఫికేషన్‌ను చూడండి"
    },
    status: "active",
    source: {
      en: "Ministry of Agriculture & Farmers Welfare, Govt of India",
      te: "వ్యవసాయ & రైతు సంక్షేమ మంత్రిత్వ శాఖ, భారత ప్రభుత్వం"
    },
    verified_date: "2026-08-24",
    url: "https://pmkisan.gov.in/",
    btn_text: {
      en: "Apply on PM-Kisan Portal",
      te: "PM-Kisan పోర్టల్‌లో దరఖాస్తు చేయండి"
    }
  },
  {
    id: "ap_annadata_sukhibhava",
    title: {
      en: "AP Annadata Sukhibhava–PM-KISAN",
      te: "ఏపీ అన్నదాత సుఖీభవ-పీఎం కిసాన్"
    },
    benefits: {
      en: "₹20,000 financial assistance per year (includes ₹6,000 PM-Kisan).",
      te: "ఏడాదికి ₹20,000 ఆర్థిక సహాయం (ఇందులో ₹6,000 పీఎం-కిసాన్ భాగం)."
    },
    eligibility: {
      en: "Landowning farmer families residing in Andhra Pradesh.",
      te: "ఆంధ్రప్రదేశ్‌లో నివసిస్తున్న భూమి ఉన్న రైతు కుటుంబాలన్నీ."
    },
    documents: {
      en: "Aadhaar Card, Pattadar Passbook, Bank Account, e-crop registration.",
      te: "ఆధార్ కార్డు, పట్టాదార్ పాస్ పుస్తకం, బ్యాంక్ ఖాతా, ఇ-పంట నమోదు వివరాలు."
    },
    last_date: {
      en: "Deadline: Check current official notification",
      te: "చివరి తేదీ: ప్రస్తుత అధికారిక నోటిఫికేషన్‌ను చూడండి"
    },
    status: "active",
    source: {
      en: "Department of Agriculture, Govt of Andhra Pradesh",
      te: "వ్యవసాయ శాఖ, ఆంధ్రప్రదేశ్ ప్రభుత్వం"
    },
    verified_date: "2026-08-24",
    url: "https://annadatasukhibhava.ap.gov.in/",
    btn_text: {
      en: "Apply on Annadata Sukhibhava Portal",
      te: "అన్నదాత సుఖీభవ పోర్టల్‌లో దరఖాస్తు చేయండి"
    }
  },
  {
    id: "pmfby",
    title: {
      en: "Pradhan Mantri Fasal Bima Yojana (PMFBY)",
      te: "ప్రధాన మంత్రి ఫసల్ బీమా యోజన (PMFBY)"
    },
    benefits: {
      en: "Financial support against crop loss due to natural calamities.",
      te: "ప్రకృతి వైపరీత్యాల వల్ల పంట నష్టపోతే ఆర్థిక సహాయం."
    },
    eligibility: {
      en: "All farmers growing notified crops in notified areas.",
      te: "నోటిఫై చేయబడిన ప్రాంతాలలో నోటిఫై చేయబడిన పంటలు సాగు చేసే రైతులు."
    },
    documents: {
      en: "Land sowing certificate, Land ownership registry, Aadhaar, Bank Details.",
      te: "పంట సాగు ధృవీకరణ పత్రం, భూమి పత్రాలు, ఆధార్, బ్యాంక్ వివరాలు."
    },
    last_date: {
      en: "Depends on state, season and notified crop (Check official notification)",
      te: "రాష్ట్రం, పంట కాలం మరియు నోటిఫై చేయబడిన పంట ఆధారంగా మారుతుంది (అధికారిక నోటిఫికేషన్‌ను చూడండి)"
    },
    status: "active",
    source: {
      en: "Ministry of Agriculture & Farmers Welfare, Govt of India",
      te: "వ్యవసాయ & రైతు సంక్షేమ మంత్రిత్వ శాఖ, భారత ప్రభుత్వం"
    },
    verified_date: "2026-08-24",
    url: "https://pmfby.gov.in/",
    btn_text: {
      en: "Apply on PMFBY Portal",
      te: "PMFBY పోర్టల్‌లో దరఖాస్తు చేయండి"
    }
  },
  {
    id: "smam",
    title: {
      en: "Sub-Mission on Agricultural Mechanization (SMAM)",
      te: "వ్యవసాయ యాంత్రీకరణ సబ్-మిషన్ (SMAM)"
    },
    benefits: {
      en: "40% to 50% subsidy on tractors, rotavators, and farm equipment.",
      te: "ట్రాక్టర్లు, రోటవేటర్లు మరియు ఇతర పరికరాలపై 40% నుండి 50% సబ్సిడీ."
    },
    eligibility: {
      en: "SC/ST, Women, Small & Marginal farmers get higher preference.",
      te: "మహిళలు, ఎస్సీ/ఎస్టీ మరియు చిన్న/సన్నకారు రైతులకు ప్రాధాన్యత."
    },
    documents: {
      en: "Aadhaar Card, Land ownership docs, Bank details, Caste Certificate (if applicable).",
      te: "ఆధార్ కార్డు, భూమి యాజమాన్య పత్రాలు, బ్యాంక్ వివరాలు, కుల ధృవీకరణ పత్రం."
    },
    last_date: {
      en: "Deadline: Check current official notification",
      te: "చివరి తేదీ: ప్రస్తుత అధికారిక నోటిఫికేషన్‌ను చూడండి"
    },
    status: "active",
    source: {
      en: "Department of Agriculture & Farmers Welfare, Govt of India",
      te: "వ్యవసాయ & రైతు సంక్షేమ శాఖ, భారత ప్రభుత్వం"
    },
    verified_date: "2026-08-24",
    url: "https://agrimachinery.nic.in/",
    btn_text: {
      en: "Apply on Agrimachinery Portal",
      te: "యాంత్రీకరణ పోర్టల్‌లో దరఖాస్తు చేయండి"
    }
  }
];

function renderExtensionServices() {
  const schemesList = document.getElementById("extension-schemes-list");
  if (!schemesList) return;

  const isTe = currentLang === "te";
  const rawAcres = registeredFarmer ? parseFloat(registeredFarmer.land_size_acres) : NaN;
  const landSize = Number.isFinite(rawAcres) && rawAcres > 0 ? rawAcres : null;
  const rawLoc = String(registeredFarmer?.location || "").trim();
  const farmerLoc = ["unknown", "not provided", "unspecified"].includes(rawLoc.toLowerCase()) ? "" : rawLoc.toLowerCase();
  const farmerCrop = String(registeredFarmer?.crop_type || "").trim();
  const farmerSeason = String(registeredFarmer?.season || "").trim();
  const apKeywords = [
    "andhra pradesh", "andhra prado", "visakhapatnam", "anakapalli", "srikakulam",
    "vizianagaram", "alluri", "parvathipuram", "nellore", "tirupati", "prakasam",
    "ongole", "chittoor", "guntur", "vijayawada", "krishna", "ntr", "bapatla",
    "palnadu", "east godavari", "west godavari", "kakinada", "eluru", "rajahmundry",
    "konaseema", "anantapur", "kurnool", "nandyal", "kadapa", "annamayya",
    "sathya sai", "kavali", "tenali", "adoni", "madanapalle", "hindupur"
  ];
  const isApLocation = Boolean(
    farmerLoc && (
      apKeywords.some(k => farmerLoc.includes(k)) ||
      /\bap\b/.test(farmerLoc)
    )
  );

  schemesList.innerHTML = "";

  const schemeSearch = (document.getElementById("scheme-search-input")?.value || "").toLowerCase();

  EXTENSION_SCHEMES.forEach(s => {
    const matchKeyword = !schemeSearch || 
      s.title.en.toLowerCase().includes(schemeSearch) ||
      s.title.te.includes(schemeSearch) ||
      s.benefits.en.toLowerCase().includes(schemeSearch) ||
      s.benefits.te.includes(schemeSearch) ||
      s.eligibility.en.toLowerCase().includes(schemeSearch) ||
      s.eligibility.te.includes(schemeSearch);

    if (!matchKeyword) return;

    let badgeBg = "#d97706";
    let eligMsgEn = "Verify on Official Portal";
    let eligMsgTe = "అధికారిక పోర్టల్‌లో తనిఖీ చేయండి";

    if (s.id === "pm_kisan") {
      if (landSize === null) {
        badgeBg = "#d97706";
        eligMsgEn = "Profile Needed (Add land size)";
        eligMsgTe = "ప్రొఫైల్ అవసరం (భూమి వివరాలు ఇవ్వండి)";
      } else if (landSize > 5.0) {
        badgeBg = "#ef4444";
        eligMsgEn = "Not Eligible (Land > 5 acres)";
        eligMsgTe = "అనర్హులు (భూమి > 5 ఎకరాలు)";
      } else {
        badgeBg = "#10b981";
        eligMsgEn = "Profile Eligible (≤ 5 ac — verify e-KYC)";
        eligMsgTe = "అర్హులు (≤ 5 ఎకరాలు — e-KYC తనిఖీ)";
      }
    } else if (s.id === "ap_annadata_sukhibhava") {
      if (!farmerLoc) {
        badgeBg = "#d97706";
        eligMsgEn = "Profile Needed (Add AP location)";
        eligMsgTe = "ప్రొఫైల్ అవసరం (AP లొకేషన్ ఇవ్వండి)";
      } else if (!isApLocation) {
        badgeBg = "#ef4444";
        eligMsgEn = "Not Eligible (AP residents only)";
        eligMsgTe = "అనర్హులు (AP నివాసితులకు మాత్రమే)";
      } else if (landSize === null) {
        badgeBg = "#d97706";
        eligMsgEn = "Profile Needed (Add land size)";
        eligMsgTe = "ప్రొఫైల్ అవసరం (భూమి వివరాలు ఇవ్వండి)";
      } else {
        badgeBg = "#10b981";
        eligMsgEn = "AP Resident Eligible (Verify Passbook)";
        eligMsgTe = "AP రైతు అర్హులు (పాస్‌బుక్ తనిఖీ)";
      }
    } else if (s.id === "pmfby") {
      if (!farmerLoc || !farmerCrop || !farmerSeason) {
        badgeBg = "#d97706";
        eligMsgEn = "Add Crop / Season / Location";
        eligMsgTe = "పంట / సీజన్ / లొకేషన్ ఇవ్వండి";
      } else {
        badgeBg = "#0284c7";
        eligMsgEn = `Check Notified Mandal (${farmerCrop} · ${farmerSeason})`;
        eligMsgTe = `మండల నోటిఫికేషన్ చూడండి (${farmerCrop})`;
      }
    } else if (s.id === "smam") {
      if (landSize !== null && landSize <= 5.0) {
        badgeBg = "#10b981";
        eligMsgEn = "Priority Eligible (Small/Marginal ≤ 5 ac)";
        eligMsgTe = "ప్రాధాన్యత అర్హత (చిన్న రైతు ≤ 5 ఎకరాలు)";
      } else {
        badgeBg = "#d97706";
        eligMsgEn = "Check Category Quota on Portal";
        eligMsgTe = "పోర్టల్‌లో అర్హత తనిఖీ చేయండి";
      }
    }

    const badgeText = isTe ? eligMsgTe : eligMsgEn;

    const schemeDiv = document.createElement("div");
    schemeDiv.className = "scheme-item";
    schemeDiv.style.cssText = "border: 1px solid var(--border-color); padding: 16px; border-radius: 12px; margin-bottom: 12px; background: var(--bg-card); position: relative;";
    
    let statusText = s.status === "closing_soon" ? (isTe ? "త్వరలో ముగుస్తుంది" : "Closing Soon") : (isTe ? "యాక్టివ్" : "Active");
    let statusColor = s.status === "closing_soon" ? "#eab308" : "#10b981";

    schemeDiv.innerHTML = `
      <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom: 8px;">
        <span class="scheme-badge" style="background:${statusColor}; font-size:11px; padding:3px 8px; border-radius:4px; color:#fff; font-weight:600;">${statusText}</span>
        <span style="background:${badgeBg}; color:#fff; font-size:11px; padding:3px 8px; border-radius:4px; font-weight:600;">${badgeText}</span>
      </div>
      <h4 style="margin: 8px 0; font-weight: 700; color: var(--text-main); font-size: 15px;">${isTe ? s.title.te : s.title.en}</h4>
      <p style="font-size:13px; margin: 4px 0; color: var(--text-main); line-height:1.4;"><strong>${isTe ? "ప్రయోజనాలు:" : "Benefits:"}</strong> ${isTe ? s.benefits.te : s.benefits.en}</p>
      <p style="font-size:13px; margin: 4px 0; color: var(--text-main); line-height:1.4;"><strong>${isTe ? "అర్హత:" : "Eligibility:"}</strong> ${isTe ? s.eligibility.te : s.eligibility.en}</p>
      <p style="font-size:13px; margin: 4px 0; color: var(--text-main); line-height:1.4;"><strong>${isTe ? "పత్రాలు:" : "Documents:"}</strong> ${isTe ? s.documents.te : s.documents.en}</p>
      <p style="font-size:13px; margin: 4px 0; color: var(--text-main); line-height:1.4;"><strong>${isTe ? "చివరి తేదీ:" : "Last Date:"}</strong> ${isTe ? s.last_date.te : s.last_date.en}</p>
      <p style="font-size:12px; margin: 8px 0 2px; color: var(--text-muted);"><strong>${isTe ? "మూలం:" : "Source:"}</strong> ${isTe ? s.source.te : s.source.en}</p>
      <p style="font-size:11px; margin: 2px 0 10px; color: var(--text-muted); font-style:italic;">${isTe ? "చివరిగా తనిఖీ చేయబడింది:" : "Last checked:"} ${s.verified_date}</p>
      <a href="${s.url}" target="_blank" rel="noopener noreferrer" class="btn primary-btn" style="display:inline-block; font-size:12px; padding: 6px 12px; text-decoration:none; text-align:center; box-sizing:border-box;">${isTe ? s.btn_text.te : s.btn_text.en} <i class="fa-solid fa-arrow-up-right-from-square"></i></a>
    `;
    schemesList.appendChild(schemeDiv);
  });
}
// Open settings modal and pre-populate with current saved values (auto-detect GPS if location missing)
function openEditProfileModal() {
  const profile = registeredFarmer || {};
  const setVal = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.value = val;
  };
  const setSelectValCI = (id, val) => {
    const el = document.getElementById(id);
    if (!el) return;
    const target = String(val || "").trim().toLowerCase();
    if (!target) {
      el.value = "";
      return;
    }
    const match = Array.from(el.options).find(o => String(o.value).trim().toLowerCase() === target);
    el.value = match ? match.value : val;
  };
  const cleanLoc = (profile.location && !["unknown", "not provided", "unspecified"].includes(String(profile.location).trim().toLowerCase()))
    ? profile.location
    : "";
  setVal("editFarmerName", profile.name || "");
  setVal("editLocation", cleanLoc);
  setVal("editLatitude", profile.latitude ?? "");
  setVal("editLongitude", profile.longitude ?? "");
  setVal("editDistrict", profile.district || "");
  setVal("editMandal", profile.mandal || "");
  setVal("editLandSize", profile.land_size_acres ?? "");
  setSelectValCI("editSeason", profile.season || "");
  setSelectValCI("editIrrigationMethod", profile.irrigation_method || "");
  setSelectValCI("editCropType", profile.crop_type || "");
  setSelectValCI("editSoilType", profile.soil_type || "");
  setVal("editSoilPH", profile.soil_ph ?? profile.soil_pH ?? "");
  setSelectValCI("editWaterAvailability", profile.water_availability || "");
  const gpsStatusEl = document.getElementById("editGpsStatus");
  if (gpsStatusEl) {
    gpsStatusEl.textContent = cleanLoc && profile.latitude != null
      ? `Saved coordinates: ${Number(profile.latitude).toFixed(4)}, ${Number(profile.longitude).toFixed(4)}`
      : "";
    gpsStatusEl.style.color = "#475569";
  }
  const editConsent = document.getElementById("editConsentCheckbox");
  const editOptIn = document.getElementById("editOptInCheckbox");
  const tsBox = document.getElementById("editConsentTimestamps");
  if (editConsent) editConsent.checked = Boolean(profile.consent);
  if (editOptIn) editOptIn.checked = Boolean(profile.opt_in);
  if (tsBox) {
    const cTs = profile.consent_timestamp ? `Consent: ${profile.consent_timestamp}` : "Consent not recorded yet";
    const oTs = profile.opt_in_timestamp ? `Opt-in updated: ${profile.opt_in_timestamp}` : "";
    tsBox.textContent = [cTs, oTs].filter(Boolean).join(" | ");
  }
  document.getElementById("editProfileModal").style.display = "block";
  if (!cleanLoc || profile.latitude == null || profile.longitude == null) {
    autoDetectGpsLocation({ target: "edit", persistIfLoggedIn: false });
  }
}

document.getElementById("editProfileBtn").addEventListener("click", openEditProfileModal);
document.getElementById("openCompleteProfileLink")?.addEventListener("click", (e) => {
  e.preventDefault();
  openEditProfileModal();
});
document.getElementById("advisorCompleteProfileLink")?.addEventListener("click", (e) => {
  e.preventDefault();
  openEditProfileModal();
});
document.getElementById("retryAdvisorEnvBtn")?.addEventListener("click", () => {
  loadAuthoritativeFarmerContext({ forceRefresh: true });
});

// Close settings modal
document.getElementById("closeEditProfileModal")?.addEventListener("click", () => {
  const modal = document.getElementById("editProfileModal");
  if (modal) modal.style.display = "none";
});

// Save settings updates cleanly to storage/backend and recalculate dashboard scores
document.getElementById("editProfileForm")?.addEventListener("submit", async (e) => {
  e.preventDefault();
  
  if (!registeredFarmer) registeredFarmer = {};
  if (!registeredFarmer.phone) {
    const savedPhone = localStorage.getItem("krushakseva_phone");
    if (savedPhone) registeredFarmer.phone = normalizePhone(savedPhone);
  }

  const getVal = (id) => (document.getElementById(id)?.value || "").trim();
  const prevLoc = String(registeredFarmer.location || "").trim();
  const newLoc = getVal("editLocation");
  const editLatVal = parseFloat(getVal("editLatitude"));
  const editLonVal = parseFloat(getVal("editLongitude"));
  const gpsChangedLoc = Number.isFinite(editLatVal) && Number.isFinite(editLonVal) && newLoc;

  if (gpsChangedLoc) {
    registeredFarmer.latitude = editLatVal;
    registeredFarmer.longitude = editLonVal;
  } else if (newLoc !== prevLoc) {
    delete registeredFarmer.latitude;
    delete registeredFarmer.longitude;
    delete registeredFarmer.lat;
    delete registeredFarmer.lon;
  }

  registeredFarmer.name = getVal("editFarmerName");
  registeredFarmer.location = newLoc;
  const distVal = getVal("editDistrict");
  const mandalVal = getVal("editMandal");
  if (distVal) {
    registeredFarmer.district = distVal;
  } else if (newLoc && newLoc !== prevLoc) {
    const locParts = newLoc.split(",").map(s => s.trim()).filter(Boolean);
    registeredFarmer.district = locParts.length >= 2 ? locParts[locParts.length - 2] : (locParts[0] || "");
  }
  if (mandalVal) registeredFarmer.mandal = mandalVal;

  const acresNum = parseFloat(getVal("editLandSize"));
  registeredFarmer.land_size_acres = Number.isFinite(acresNum) && acresNum > 0 ? acresNum : null;
  registeredFarmer.season = getVal("editSeason");
  registeredFarmer.irrigation_method = getVal("editIrrigationMethod");
  registeredFarmer.crop_type = getVal("editCropType");
  registeredFarmer.soil_type = getVal("editSoilType");
  const phNum = parseFloat(getVal("editSoilPH"));
  registeredFarmer.soil_ph = Number.isFinite(phNum) ? phNum : null;
  delete registeredFarmer.soil_pH;
  registeredFarmer.water_availability = getVal("editWaterAvailability");
  const editConsentEl = document.getElementById("editConsentCheckbox");
  const editOptInEl = document.getElementById("editOptInCheckbox");
  if (editConsentEl) registeredFarmer.consent = Boolean(editConsentEl.checked);
  if (editOptInEl) registeredFarmer.opt_in = Boolean(editConsentEl ? (editConsentEl.checked && editOptInEl.checked) : editOptInEl.checked);
  
  saveLocalProfile(registeredFarmer);

  if (registeredFarmer.phone) {
    try {
      const res = await fetch(`${BACKEND_URL}/api/farmer-profile`, {
        method: "POST",
        headers: getFarmerAuthHeaders(),
        body: JSON.stringify(registeredFarmer)
      });
      if (!res.ok) {
        const errBody = await res.json().catch(() => ({}));
        alert(errBody.error || "Could not save profile to server.");
        return;
      }
      const updated = await res.json();
      saveLocalProfile(updated);
    } catch (syncErr) {
      alert("Connection error saving profile: " + syncErr.message);
      return;
    }
  }
  
  // Close modal and synchronously refresh authoritative SQLite context & completeness banner
  document.getElementById("editProfileModal").style.display = "none";
  updateDashboardWithProfile(registeredFarmer);
  await loadAuthoritativeFarmerContext({ forceRefresh: true });
  
  alert(currentLang === "te" ? "ప్రొఫైల్ విజయవంతంగా నవీకరించబడింది!" : "Profile updated successfully!");
});

// ---------- PHASE 5: ADMIN OPS DASHBOARD (SQLITE-ONLY, ADMIN_TOKEN REQUIRED) ----------
async function loadAdminOpsDashboard() {
  const token = (document.getElementById("adminTokenInput")?.value || "").trim();
  const emptyBox = document.getElementById("adminDashboardEmptyState");
  const contentBox = document.getElementById("adminDashboardContent");
  if (!token) {
    if (emptyBox) {
      emptyBox.style.display = "block";
      emptyBox.textContent = "ADMIN_TOKEN is required to load operational metrics.";
    }
    if (contentBox) contentBox.style.display = "none";
    return;
  }

  try {
    const res = await fetch(`${BACKEND_URL}/api/admin/summary`, {
      headers: { "Authorization": `Bearer ${token}` }
    });
    const data = await res.json();
    if (!res.ok) {
      if (emptyBox) {
        emptyBox.style.display = "block";
        emptyBox.textContent = data.error || `Unauthorized (${res.status})`;
      }
      if (contentBox) contentBox.style.display = "none";
      return;
    }

    if (!data.has_data) {
      if (emptyBox) {
        emptyBox.style.display = "block";
        emptyBox.textContent = "SQLite database currently has no farmers, calls, or follow-ups recorded.";
      }
      if (contentBox) contentBox.style.display = "none";
      return;
    }

    if (emptyBox) emptyBox.style.display = "none";
    if (contentBox) contentBox.style.display = "block";

    const sim = data.calls_by_mode?.simulated || { total: 0, calls: 0, sms: 0 };
    const live = data.calls_by_mode?.live || { total: 0, calls: 0, sms: 0 };
    const kpiGrid = document.getElementById("adminKpiGrid");
    if (kpiGrid) {
      kpiGrid.innerHTML = [
        `<div style="padding:12px; background:var(--bg-card); border:1px solid var(--border-color); border-radius:8px;"><strong>Farmers (Opted In / Out)</strong><div style="font-size:20px; font-weight:700;">${data.farmers_count} <span style="font-size:12px; color:var(--text-muted);">(${data.opted_in_count} in / ${data.opt_out_count} out)</span></div></div>`,
        `<div style="padding:12px; background:var(--bg-card); border:1px solid var(--border-color); border-radius:8px;"><strong>Simulated Calls / SMS</strong><div style="font-size:20px; font-weight:700;">${sim.calls} / ${sim.sms}</div></div>`,
        `<div style="padding:12px; background:var(--bg-card); border:1px solid var(--border-color); border-radius:8px;"><strong>Live Calls / SMS</strong><div style="font-size:20px; font-weight:700;">${live.calls} / ${live.sms}</div></div>`,
        `<div style="padding:12px; background:var(--bg-card); border:1px solid var(--border-color); border-radius:8px;"><strong>Total Logged Interactions</strong><div style="font-size:20px; font-weight:700;">${data.calls_count}</div></div>`,
      ].join("");
    }

    const outBox = document.getElementById("adminOutcomesList");
    if (outBox) {
      const o = data.outcomes_by_key || {};
      outBox.innerHTML = `
        <div>Key 1 (Advice): <strong>${o.key_1_advice || 0}</strong></div>
        <div>Key 2 (AI Question): <strong>${o.key_2_qa || 0}</strong></div>
        <div>Key 3 (SMS): <strong>${o.key_3_sms || 0}</strong></div>
        <div>Key 9 (Opt-Out): <strong>${o.key_9_opt_out || 0}</strong></div>
        <div>Timeout / No Input: <strong>${o.timeout || 0}</strong></div>
      `;
    }

    const fupBox = document.getElementById("adminFollowupsLatencyBox");
    if (fupBox) {
      const fup = data.followups_summary || {};
      const lat = data.avg_latency_ms || {};
      const latStr = lat.samples > 0
        ? `STT ${lat.stt_ms ?? "—"} ms | LLM ${lat.llm_ms ?? "—"} ms | TTS ${lat.tts_ms ?? "—"} ms (${lat.samples} turn(s))`
        : "No Key 2 voice latency samples recorded yet.";
      fupBox.innerHTML = `
        <div>Follow-ups: <strong>${fup.total || 0}</strong> total (Sent: ${fup.sent || 0}, Answered: ${fup.answered || 0})</div>
        <div>Replies — Yes (Improved): <strong>${fup.improved_yes || 0}</strong> | No: <strong>${fup.improved_no || 0}</strong></div>
        <div style="margin-top:6px;">Avg Voice Latency: <strong>${latStr}</strong></div>
      `;
    }

    const hotBox = document.getElementById("adminHotspotsBox");
    if (hotBox) {
      const dists = (data.high_risk_by_district || []).map(x => `${x.district}: ${x.count}`).join(", ") || "None";
      const crops = (data.high_risk_by_crop || []).map(x => `${x.crop}: ${x.count}`).join(", ") || "None";
      hotBox.innerHTML = `<div><strong>By District:</strong> ${dists}</div><div><strong>By Crop:</strong> ${crops}</div>`;
    }

    const qBox = document.getElementById("adminTopQuestionsBox");
    if (qBox) {
      const qs = data.top_key2_questions || [];
      qBox.innerHTML = qs.length
        ? qs.map(item => `<div>• ${item.question} (${item.count})</div>`).join("")
        : "No Key 2 questions recorded yet.";
    }
  } catch (err) {
    if (emptyBox) {
      emptyBox.style.display = "block";
      emptyBox.textContent = "Failed to load Admin Dashboard: " + err.message;
    }
  }
}

document.getElementById("loadAdminDashboardBtn")?.addEventListener("click", loadAdminOpsDashboard);
document.getElementById("adminRunAlertsBtn")?.addEventListener("click", async () => {
  const token = (document.getElementById("adminTokenInput")?.value || "").trim();
  if (!token) return alert("Enter ADMIN_TOKEN first.");
  const res = await fetch(`${BACKEND_URL}/api/admin/run-alerts`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "Authorization": `Bearer ${token}` },
    body: JSON.stringify({ dry_run: false, mode: "simulation", ignore_quiet_hours: true })
  });
  const body = await res.json();
  if (!res.ok) return alert(body.error || "Failed to run alerts.");
  await loadAdminOpsDashboard();
});
document.getElementById("exportCallLogCsvBtn")?.addEventListener("click", async () => {
  const token = (document.getElementById("adminTokenInput")?.value || "").trim();
  if (!token) return alert("Enter ADMIN_TOKEN first.");
  const res = await fetch(`${BACKEND_URL}/api/admin/export-call-log.csv`, {
    headers: { "Authorization": `Bearer ${token}` }
  });
  if (!res.ok) return alert("CSV export unauthorized or failed.");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "kisan_alert_call_log.csv";
  a.click();
  URL.revokeObjectURL(url);
});
