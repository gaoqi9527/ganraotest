package com.emc.feature.audio

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.MediaPlayer
import com.emc.common.base.TestModule
import com.emc.common.base.TestStatus
import dagger.hilt.android.qualifiers.ApplicationContext
import java.io.File
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class MusicTestModule @Inject constructor(
    @ApplicationContext private val context: Context
) : TestModule {

    override val id = "music"
    override val name = "音乐播放"

    private var player: MediaPlayer? = null
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private var previousVolume: Int = -1

    @Volatile
    private var running = false

    override fun start() {
        if (running) return
        running = true
        try {
            setMusicVolumeToMax()
            // 统一使用 APK 内置音源，保证各样机一致；旧机 push 的 emc_audio.mp3 不再优先
            try {
                playFromRaw(R.raw.emc_audio)
            } catch (e: Exception) {
                val externalAudio = File(context.getExternalFilesDir(null), "emc_audio.mp3")
                if (externalAudio.exists()) {
                    playFromFile(externalAudio.absolutePath)
                } else {
                    throw e
                }
            }
        } catch (e: Exception) {
            running = false
            restoreMusicVolume()
            throw e
        }
    }

    override fun stop() {
        running = false
        player?.let {
            if (it.isPlaying) it.stop()
            it.release()
        }
        player = null
        restoreMusicVolume()
    }

    override fun getStatus(): TestStatus {
        return if (running) TestStatus.RUNNING else TestStatus.IDLE
    }

    private fun playFromFile(path: String) {
        player = MediaPlayer().apply {
            setAudioAttributes(mediaAttributes())
            setDataSource(path)
            isLooping = true
            prepare()
            start()
        }
    }

    private fun playFromRaw(resId: Int) {
        val afd = context.resources.openRawResourceFd(resId)
        player = MediaPlayer().apply {
            setAudioAttributes(mediaAttributes())
            setDataSource(afd.fileDescriptor, afd.startOffset, afd.length)
            afd.close()
            isLooping = true
            prepare()
            start()
        }
    }

    private fun mediaAttributes() = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
        .build()

    private fun setMusicVolumeToMax() {
        previousVolume = audioManager.getStreamVolume(AudioManager.STREAM_MUSIC)
        val max = audioManager.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
        audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, max, 0)
    }

    private fun restoreMusicVolume() {
        if (previousVolume >= 0) {
            audioManager.setStreamVolume(AudioManager.STREAM_MUSIC, previousVolume, 0)
            previousVolume = -1
        }
    }
}
