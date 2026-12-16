ENTRY(Reset_Handler)
MEMORY {
  APP (rx) : ORIGIN = 0x08000000, LENGTH = 56K
  RAM (rwx): ORIGIN = 0x20000000, LENGTH = 8K
}
_estack = ORIGIN(RAM) + LENGTH(RAM);
SECTIONS {
  .isr_vector : { KEEP(*(.isr_vector)) } > APP
  .text : { *(.text*) *(.rodata*) . = ALIGN(4); } > APP
  .ARM.exidx : { *(.ARM.exidx*) } > APP
  .data : {
    . = ALIGN(4); _sdata = .; *(.data*) . = ALIGN(4); _edata = .;
  } > RAM AT>APP
  _sidata = LOADADDR(.data);
  .bss (NOLOAD) : {
    . = ALIGN(4); _sbss = .; *(.bss*) *(COMMON) . = ALIGN(4); _ebss = .;
  } > RAM
  ASSERT(_estack - _ebss >= 2048, "Need 2 KiB or more available for stack")
  ASSERT(LOADADDR(.data) + SIZEOF(.data) <= 0x0800e000, "Application overlaps boot journal")
  /DISCARD/ : { *(.comment*) *(.note*) }
}
