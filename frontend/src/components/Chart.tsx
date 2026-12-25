import { useEffect, useRef, useState } from 'react'
import type { ECElementEvent, EChartsOption } from 'echarts'
import { BarChart, LineChart, ScatterChart } from 'echarts/charts'
import { GridComponent, LegendComponent, MarkLineComponent, TooltipComponent } from 'echarts/components'
import * as echarts from 'echarts/core'
import { CanvasRenderer } from 'echarts/renderers'
import { chartTheme } from '../meta'
import { usePrefs } from '../prefs'

// 只装用到的图形和组件；页面里用了新的图表类型，要在这里登记，否则画不出来
echarts.use([
  BarChart, LineChart, ScatterChart,
  GridComponent, LegendComponent, MarkLineComponent, TooltipComponent, CanvasRenderer,
])

const NARROW = 480

interface Props {
  option: EChartsOption
  /** 图表名称，读屏软件朗读用 */
  label: string
  height?: number | string
  onClick?: (params: ECElementEvent) => void
}

export default function Chart({ option, label, height = 300, onClick }: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const chartRef = useRef<echarts.ECharts | null>(null)
  const [narrow, setNarrow] = useState(false)
  const { theme } = usePrefs()

  useEffect(() => {
    const host = ref.current
    if (!host) return
    const chart = echarts.init(host, theme === 'dark' ? 'dark' : undefined)
    chartRef.current = chart
    // 跟随容器而不是窗口：栅格换列、卡片展开时窗口尺寸并没有变
    const observer = new ResizeObserver(() => {
      if (host.clientWidth !== chart.getWidth() || host.clientHeight !== chart.getHeight()) chart.resize()
      setNarrow(host.clientWidth < NARROW)
    })
    observer.observe(host)
    return () => {
      observer.disconnect()
      chart.dispose()
      chartRef.current = null
    }
  }, [theme])

  useEffect(() => {
    const { axisLabel, grid } = chartTheme(theme)
    // 窄屏图例排成一行可翻页，否则折成两三行会压住坐标轴和曲线
    const legend = narrow && option.legend
      ? { legend: { ...option.legend, type: 'scroll', pageIconColor: axisLabel, pageIconInactiveColor: grid, pageTextStyle: { color: axisLabel } } }
      : {}
    // 暗色主题自带深底色，统一改为透明由页面卡片承接
    chartRef.current?.setOption({ backgroundColor: 'transparent', ...option, ...legend } as EChartsOption, { notMerge: true })
  }, [option, theme, narrow])

  useEffect(() => {
    const chart = chartRef.current
    if (!chart || !onClick) return
    chart.on('click', (params) => onClick(params as ECElementEvent))
    return () => {
      chart.off('click')
    }
  }, [onClick, theme])

  return <div ref={ref} role="img" aria-label={label} style={{ width: '100%', height }} />
}
