<!DOCTYPE qgis PUBLIC 'http://mrcc.com/qgis.dtd' 'SYSTEM'>
<qgis version="3.28.0-Firenze" styleCategories="Symbology">
  <pipe>
    <rasterrenderer type="singlebandpseudocolor" opacity="0.9" band="1" alphaBand="-1" classificationMin="-3" classificationMax="3" nodataColor="">
      <rastershader>
        <colorrampshader colorRampType="INTERPOLATED" classificationMode="1" clip="0" minimumValue="-3" maximumValue="3">
          <item value="-3" color="#8c510a" label="-3 m (ground lowered: cut, refill)" alpha="255"/>
          <item value="-0.5" color="#d8b365" label="-0.5 m" alpha="255"/>
          <item value="0" color="#f5f5f5" label="0" alpha="255"/>
          <item value="0.5" color="#5ab4ac" label="0.5 m" alpha="255"/>
          <item value="3" color="#01665e" label="3 m (ground raised: crest)" alpha="255"/>
        </colorrampshader>
      </rastershader>
    </rasterrenderer>
    <brightnesscontrast brightness="0" contrast="0" gamma="1"/>
    <huesaturation colorizeOn="0" saturation="0" grayscaleMode="0"/>
    <rasterresampler maxOversampling="2"/>
  </pipe>
  <blendMode>0</blendMode>
</qgis>
