import os

html_path = "index.html"
script_path = "script.js"

# 1. Update index.html
if os.path.exists(html_path):
    with open(html_path, "r", encoding="utf-8") as f:
        html = f.read()
    
    # Add Modal before </body>
    modal_code = """
<!-- Edit Profile Settings Modal -->
<div id="editProfileModal" class="modal" style="display: none; position: fixed; z-index: 1000; left: 0; top: 0; width: 100%; height: 100%; overflow: auto; background-color: rgba(0,0,0,0.4); padding-top: 60px;">
  <div class="modal-content" style="background-color: #fefefe; margin: 5% auto; padding: 20px; border: 1px solid #888; width: 80%; max-width: 450px; border-radius: 12px; box-shadow: 0 4px 6px rgba(0,0,0,0.1);">
    <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #eee; padding-bottom: 10px;">
      <h3 style="margin: 0; font-size: 18px; color: #1e293b;">Edit Farm Profile / సెట్టింగులు</h3>
      <span id="closeEditProfileModal" style="color: #aaa; font-size: 28px; font-weight: bold; cursor: pointer;">&times;</span>
    </div>
    <form id="editProfileForm" style="margin-top: 15px; display: flex; flex-direction: column; gap: 12px;">
      <div>
        <label style="display: block; margin-bottom: 4px; font-size: 14px; font-weight: 600; color: #475569;">Crop Type (పంట రకం)</label>
        <select id="editCropType" style="width: 100%; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px;">
          <option value="Tomato">Tomato (టొమాటో)</option>
          <option value="Potato">Potato (బంగాళాదుంప)</option>
          <option value="Rice">Rice (వరి)</option>
          <option value="Groundnut">Groundnut (వేరుశనగ)</option>
          <option value="Maize">Maize/Corn (మొక్కజొన్న)</option>
          <option value="Grape">Grape (ద్రాక్ష)</option>
          <option value="Apple">Apple (ఆపిల్)</option>
          <option value="Wheat">Wheat (గోధుమ)</option>
          <option value="other">Other (ఇతర)</option>
        </select>
      </div>
      <div>
        <label style="display: block; margin-bottom: 4px; font-size: 14px; font-weight: 600; color: #475569;">Soil Type (నేల రకం)</label>
        <select id="editSoilType" style="width: 100%; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px;">
          <option value="Alluvial">Alluvial (ఒండ్రు నేల)</option>
          <option value="Black">Black (నల్ల రేగడి)</option>
          <option value="Red">Red (ఎర్ర నేల)</option>
          <option value="Sandy">Sandy (ఇసుక నేల)</option>
          <option value="Clayey">Clayey (బంకమట్టి నేల)</option>
        </select>
      </div>
      <div>
        <label style="display: block; margin-bottom: 4px; font-size: 14px; font-weight: 600; color: #475569;">Soil pH (నేల pH)</label>
        <input type="number" id="editSoilPH" step="0.1" min="1" max="14" style="width: 100%; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px;">
      </div>
      <div>
        <label style="display: block; margin-bottom: 4px; font-size: 14px; font-weight: 600; color: #475569;">Water Availability (నీటి వసతి)</label>
        <select id="editWaterAvailability" style="width: 100%; padding: 8px; border: 1px solid #cbd5e1; border-radius: 6px;">
          <option value="High">High (ఎక్కువ)</option>
          <option value="Medium">Medium (మధ్యస్థం)</option>
          <option value="Low">Low (తక్కువ)</option>
        </select>
      </div>
      <button type="submit" class="btn primary-btn" style="background: #10b981; border-color: #059669; padding: 10px; color: white; border-radius: 6px; font-weight: bold; cursor: pointer; margin-top: 10px;">Save Changes / సేవ్ చేయండి</button>
    </form>
  </div>
</div>
"""
    if "editProfileModal" not in html:
        html = html.replace("</body>", modal_code + "\\n</body>")
        
    # Add Button next to emergency buttons in the banner
    btn_code = """<button id="editProfileBtn" class="btn secondary-btn" style="background: #0f766e; border-color: #0d9488; padding: 10px 18px; font-size: 13px; font-weight: 700; border-radius: 8px; color: white; cursor: pointer; margin-left: 8px;"><i class="fa-solid fa-gear"></i> Edit Farm Profile</button>"""
    if "editProfileBtn" not in html:
        for target in ['id="triggerEmergencyBtn" class="btn primary-btn"', 'id="callMyNumberBtn" class="btn primary-btn"']:
            if target in html:
                pos = html.find("</button>", html.find(target))
                if pos != -1:
                    html = html[:pos+9] + "\\n                " + btn_code + html[pos+9:]
                    break

    with open(html_path, "w", encoding="utf-8") as f:
        f.write(html)
    print("index.html updated successfully!")

# 2. Update script.js
if os.path.exists(script_path):
    with open(script_path, "r", encoding="utf-8") as f:
        script = f.read()
        
    handlers = """
// Open settings modal and pre-populate with current saved values
if (document.getElementById("editProfileBtn")) {
  document.getElementById("editProfileBtn").addEventListener("click", () => {
    const profile = registeredFarmer || {};
    document.getElementById("editCropType").value = profile.crop_type || "Tomato";
    document.getElementById("editSoilType").value = profile.soil_type || "Alluvial";
    document.getElementById("editSoilPH").value = profile.soil_pH || 6.5;
    document.getElementById("editWaterAvailability").value = profile.water_availability || "Medium";
    document.getElementById("editProfileModal").style.display = "block";
  });
}

if (document.getElementById("closeEditProfileModal")) {
  document.getElementById("closeEditProfileModal").addEventListener("click", () => {
    document.getElementById("editProfileModal").style.display = "none";
  });
}

if (document.getElementById("editProfileForm")) {
  document.getElementById("editProfileForm").addEventListener("submit", (e) => {
    e.preventDefault();
    
    if (!registeredFarmer) registeredFarmer = {};
    
    registeredFarmer.crop_type = document.getElementById("editCropType").value;
    registeredFarmer.soil_type = document.getElementById("editSoilType").value;
    registeredFarmer.soil_pH = parseFloat(document.getElementById("editSoilPH").value);
    registeredFarmer.water_availability = document.getElementById("editWaterAvailability").value;
    
    localStorage.setItem("kisanFarmerProfile", JSON.stringify(registeredFarmer));
    
    // Close modal and recalculate all dynamic scores
    document.getElementById("editProfileModal").style.display = "none";
    updateDashboardWithProfile();
    loadFarmRiskAssessment();
    if (typeof calculateFarmHealthScore === "function") {
      calculateFarmHealthScore();
    }
    
    alert(currentLang === "te" ? "ప్రొఫైల్ విజయవంతంగా నవీకరించబడింది!" : "Profile updated successfully!");
  });
}
"""
    if "editProfileBtn" not in script:
        with open(script_path, "a", encoding="utf-8") as f:
            f.write("\\n" + handlers)
        print("script.js updated successfully!")
    else:
        print("script.js is already updated!")

print("All updates completed successfully!")