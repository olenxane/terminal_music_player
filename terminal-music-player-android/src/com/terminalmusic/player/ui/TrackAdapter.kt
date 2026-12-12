package com.terminalmusic.player.ui

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.drawable.GradientDrawable
import android.view.View
import android.view.ViewGroup
import android.widget.BaseAdapter
import android.widget.TextView
import com.terminalmusic.player.R
import com.terminalmusic.player.core.LyricsParser
import com.terminalmusic.player.model.ThemeColors
import com.terminalmusic.player.model.Track

class TrackAdapter(
    private val context: Context,
    private var items: List<Track>,
    private var theme: ThemeColors
) : BaseAdapter() {

    var playingIndex: Int = -1
    var queuedIndices: Set<Int> = emptySet()

    fun update(list: List<Track>, themeColors: ThemeColors) {
        items = list
        theme = themeColors
        notifyDataSetChanged()
    }

    fun setMarks(playing: Int, queued: Set<Int>) {
        playingIndex = playing
        queuedIndices = queued
        notifyDataSetChanged()
    }

    override fun getCount(): Int = items.size
    override fun getItem(position: Int): Track = items[position]
    override fun getItemId(position: Int): Long = items[position].id

    override fun getView(position: Int, convertView: View?, parent: ViewGroup?): View {
        val view = convertView
            ?: android.view.LayoutInflater.from(context).inflate(R.layout.item_track, parent, false)
        val track = items[position]
        val title = view.findViewById<TextView>(R.id.tvItemTitle)
        val sub = view.findViewById<TextView>(R.id.tvItemSub)
        val mark = view.findViewById<TextView>(R.id.tvItemMark)

        title.text = track.title
        title.setTextColor(theme.text)
        val dur = if (track.durationMs > 0) LyricsParser.formatTime(track.durationMs) else "--:--"
        sub.text = "${track.displayArtist()} · $dur"
        sub.setTextColor(theme.dim)

        val marks = StringBuilder()
        if (position == playingIndex) marks.append("▶ 播放中")
        if (position in queuedIndices) {
            if (marks.isNotEmpty()) marks.append("  ")
            marks.append("队列")
        }
        mark.text = marks.toString()
        mark.setTextColor(theme.secondary)

        val bg = GradientDrawable()
        bg.setColor(if (position == playingIndex) theme.bgBar else theme.background)
        view.background = bg
        return view
    }
}
