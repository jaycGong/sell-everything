(function() {
  var style = getComputedStyle(document.documentElement);
  var accent = style.getPropertyValue('--accent').trim();
  var accent2 = style.getPropertyValue('--accent2').trim();
  var ink = style.getPropertyValue('--ink').trim();
  var muted = style.getPropertyValue('--muted').trim();
  var rule = style.getPropertyValue('--rule').trim();
  var bg2 = style.getPropertyValue('--bg2').trim();
  var success = style.getPropertyValue('--success').trim();
  var warning = style.getPropertyValue('--warning').trim();
  var danger = style.getPropertyValue('--danger').trim();

  // --- Chart: Synergy Radar ---
  var synergyChart = echarts.init(document.getElementById('synergy-chart'), null, { renderer: 'svg' });

  synergyChart.setOption({
    animation: false,
    tooltip: {
      appendToBody: true,
      backgroundColor: bg2,
      borderColor: rule,
      textStyle: { color: ink }
    },
    legend: {
      data: ['当前水平', 'Phase 1 后', 'Phase 3 目标'],
      textStyle: { color: muted },
      bottom: 0
    },
    radar: {
      indicator: [
        { name: '系统自动化', max: 100 },
        { name: '数据资产', max: 100 },
        { name: '判断力', max: 100 },
        { name: '信任资产', max: 100 }
      ],
      shape: 'polygon',
      splitNumber: 4,
      axisName: {
        color: ink,
        fontSize: 13,
        fontWeight: 500
      },
      splitLine: {
        lineStyle: { color: rule }
      },
      splitArea: {
        show: true,
        areaStyle: {
          color: ['rgba(56,189,248,0.02)', 'rgba(56,189,248,0.04)']
        }
      },
      axisLine: {
        lineStyle: { color: rule }
      }
    },
    series: [{
      type: 'radar',
      data: [
        {
          value: [75, 35, 20, 15],
          name: '当前水平',
          lineStyle: { color: danger, width: 2 },
          itemStyle: { color: danger },
          areaStyle: {
            color: {
              type: 'radial',
              x: 0.5, y: 0.5, r: 0.5,
              colorStops: [
                { offset: 0, color: 'rgba(248,113,113,0.2)' },
                { offset: 1, color: 'rgba(248,113,113,0.05)' }
              ]
            }
          }
        },
        {
          value: [80, 50, 35, 30],
          name: 'Phase 1 后',
          lineStyle: { color: warning, width: 2 },
          itemStyle: { color: warning },
          areaStyle: {
            color: {
              type: 'radial',
              x: 0.5, y: 0.5, r: 0.5,
              colorStops: [
                { offset: 0, color: 'rgba(251,191,36,0.2)' },
                { offset: 1, color: 'rgba(251,191,36,0.05)' }
              ]
            }
          }
        },
        {
          value: [90, 75, 65, 55],
          name: 'Phase 3 目标',
          lineStyle: { color: success, width: 2 },
          itemStyle: { color: success },
          areaStyle: {
            color: {
              type: 'radial',
              x: 0.5, y: 0.5, r: 0.5,
              colorStops: [
                { offset: 0, color: 'rgba(74,222,128,0.25)' },
                { offset: 1, color: 'rgba(74,222,128,0.05)' }
              ]
            }
          }
        }
      ]
    }]
  });

  window.addEventListener('resize', function() { synergyChart.resize(); });

})();
