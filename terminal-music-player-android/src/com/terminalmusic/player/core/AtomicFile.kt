package com.terminalmusic.player.core

import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption

/** 先写临时文件再原子替换：进程中途被杀也不会留下半截 JSON */
class AtomicFile(private val file: File) {

    fun readOrNull(): ByteArray? = if (file.isFile) file.readBytes() else null

    @Synchronized
    fun write(bytes: ByteArray) {
        val tmp = File(file.path + ".tmp")
        try {
            FileOutputStream(tmp).use { out ->
                out.write(bytes)
                out.fd.sync()
            }
            Files.move(
                tmp.toPath(), file.toPath(),
                StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING
            )
        } finally {
            tmp.delete()
        }
    }
}
