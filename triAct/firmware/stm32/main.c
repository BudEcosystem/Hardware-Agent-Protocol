#include "board.h"
#include "pod.h"
#include "sensors.h"
#include "clutch.h"

static pod_state pod;
static volatile uint32_t now_ms, invalid_edges;
static volatile int32_t encoder;
#ifdef TRIACT_CLUTCH
static volatile uint32_t encoder_activity, last_clutch_us;
static volatile enum pod_clutch clutch_result = POD_CL_INVALID;
static clutch_scan clutch = {.result=POD_CL_INVALID};
#endif
static volatile uint16_t vm_mv;
static volatile uint8_t head, tail, rx_ring[RX_RING_SIZE];
static volatile bool rx_error;
static uint32_t previous_tick_us;
static uint8_t previous_ab;
static bool adc_ok;
static const uint32_t *const uid = (const uint32_t *)UID_BASE;

/* Freestanding C, no static constructors. Called by the unmodified ST startup. */
void __libc_init_array(void) {}

static void mode(GPIO_TypeDef *port, unsigned pin, uint32_t m) {
    uint32_t shift = pin * 2u;
    port->MODER = (port->MODER & ~(3u << shift)) | (m << shift);
}

static void alt1(unsigned pin) {
    unsigned shift = pin * 4u; /* all used alternate-function pins are PA0..7 */
    GPIOA->AFR[0] = (GPIOA->AFR[0] & ~(15u << shift)) | (1u << shift);
    mode(GPIOA, pin, 2);
}

static void wait_us(uint32_t us) {
    uint32_t start = TIM2->CNT;
    while (TIM2->CNT - start < us) {}
}

static bool wait_set(volatile uint32_t *reg, uint32_t mask, bool wanted, uint32_t timeout_us) {
    uint32_t start = TIM2->CNT;
    while (((*reg & mask) != 0u) != wanted)
        if (TIM2->CNT - start >= timeout_us) return false;
    return true;
}

static void emergency_stop(void) {
    RCC->IOPENR |= RCC_IOPENR_GPIOBEN;
    (void)RCC->IOPENR;
    GPIOB->BRR = BRIDGE_PIN | ARM_PIN | DE_PIN;
    mode(GPIOB, 2, 1);
    mode(GPIOB, 0, 1);
    for (;;) {} /* Independent watchdog resets the part. External ARM pull-down covers reset. */
}

void HardFault_Handler(void) { emergency_stop(); }
void NMI_Handler(void) { emergency_stop(); }

static void hardware_init(void) {
    RCC->IOPENR |= RCC_IOPENR_GPIOAEN | RCC_IOPENR_GPIOBEN;
    (void)RCC->IOPENR;
    GPIOB->BRR = BRIDGE_PIN | ARM_PIN | DE_PIN;
    mode(GPIOB, 2, 1);
    mode(GPIOB, 0, 1);
    mode(GPIOB, 1, 1);
    mode(GPIOB, 9, 0);
#ifdef TRIACT_CLUTCH
    mode(GPIOB,6,0);
    GPIOB->PUPDR=(GPIOB->PUPDR & ~((3u<<18)|(3u<<12))) | (2u<<18) | (1u<<12);
#else
    GPIOB->PUPDR = (GPIOB->PUPDR & ~(3u << 18)) | (1u << 18);
#endif
#ifdef TRIACT_CLUTCH
    GPIOA->BRR = (1u<<10) | (1u<<11);
    mode(GPIOA,10,1); mode(GPIOA,11,1);
    mode(GPIOA,8,0); mode(GPIOA,9,0); /* open collectors, board-side pullups */
#endif
    GPIOA->BRR = DIR_PIN | (1u << 6);
    mode(GPIOA, 6, 1);
    mode(GPIOA, 7, 1);
    /* Direct reset entry; no bootloader/prescaler/crystal dependency. */
    RCC->CR |= RCC_CR_HSION;
    while (!(RCC->CR & RCC_CR_HSIRDY)) {}
    RCC->CR &= ~RCC_CR_HSIDIV;
    RCC->CFGR &= ~(RCC_CFGR_SW | RCC_CFGR_HPRE | RCC_CFGR_PPRE);
    while (RCC->CFGR & RCC_CFGR_SWS) {}
    RCC->APBENR1 |= RCC_APBENR1_TIM2EN | RCC_APBENR1_TIM3EN | RCC_APBENR1_USART2EN;
    RCC->APBENR2 |= RCC_APBENR2_ADCEN;
    (void)RCC->APBENR2;
    TIM2->PSC = HSI_HZ / 1000000u - 1u;
    TIM2->ARR = UINT32_MAX;
    TIM2->EGR = TIM_EGR_UG;
    TIM2->CR1 = TIM_CR1_CEN;

    /* STM32G0 IWDG runs from LSI independently of the CPU and SysTick. */
    IWDG->KR = 0xcccc;
    IWDG->KR = 0x5555;
    IWDG->PR = 3; /* /32 */
    IWDG->RLR = 250;
    while (IWDG->SR) {}
    IWDG->KR = 0xaaaa;

    TIM3->PSC = HSI_HZ / 1000000u - 1u;
    TIM3->ARR = 19;
    TIM3->CCR1 = 8;
    TIM3->CCMR1 = 7u << TIM_CCMR1_OC1M_Pos; /* PWM2: low until compare, high to overflow */
    TIM3->CR1 = TIM_CR1_OPM;
    TIM3->EGR = TIM_EGR_UG;
    TIM3->CCER = TIM_CCER_CC1E;
    alt1(6);
    mode(GPIOA, 0, 0); /* external quadrature conditioning */
    mode(GPIOA, 1, 0);
    mode(GPIOA, 4, 3);
    mode(GPIOA, 5, 0);
    alt1(2);
    alt1(3);
    USART2->BRR = (HSI_HZ + 115200u / 2u) / 115200u;
    USART2->CR1 = USART_CR1_UE | USART_CR1_TE | USART_CR1_RE | USART_CR1_RXNEIE_RXFNEIE;
    USART2->CR3 = USART_CR3_EIE;
    if (!wait_set(&USART2->ISR, USART_ISR_TEACK, true, 1000) ||
        !wait_set(&USART2->ISR, USART_ISR_REACK, true, 1000)) emergency_stop();
}

static bool adc_init(void) {
    ADC1->CFGR2 = ADC_CFGR2_CKMODE_0; /* PCLK/2 = 8 MHz */
    ADC1->CR = ADC_CR_ADVREGEN;
    ADC1_COMMON->CCR |= ADC_CCR_VREFEN;
    wait_us(30);
    ADC1->CR |= ADC_CR_ADCAL;
    if (!wait_set(&ADC1->CR, ADC_CR_ADCAL, false, 1000)) return false;
    wait_us(2);
    ADC1->SMPR = ADC_SMPR_SMP1; /* 160.5 sample clocks */
    ADC1->CFGR1 = ADC_CFGR1_DISCEN; /* one channel per software trigger */
    ADC1->ISR = ADC_ISR_CCRDY;
    ADC1->CHSELR = ADC_CHSELR_CHSEL4 | ADC_CHSELR_CHSEL13;
    if (!wait_set(&ADC1->ISR, ADC_ISR_CCRDY, true, 1000)) return false;
    ADC1->ISR = ADC_ISR_ADRDY | ADC_ISR_EOS | ADC_ISR_EOC | ADC_ISR_OVR;
    ADC1->CR |= ADC_CR_ADEN;
    return wait_set(&ADC1->ISR, ADC_ISR_ADRDY, true, 1000);
}

static uint16_t sample_vm(void) {
    if (!adc_ok) return 0;
    uint32_t code[2];
    ADC1->ISR = ADC_ISR_EOS | ADC_ISR_EOC | ADC_ISR_OVR;
    for (unsigned k = 0; k < 2; ++k) {
        ADC1->CR |= ADC_CR_ADSTART;
        if (!wait_set(&ADC1->ISR, ADC_ISR_EOC, true, 100) ||
            (ADC1->ISR & ADC_ISR_OVR) || ((ADC1->ISR & ADC_ISR_EOS) != 0u) != (k == 1)) {
            adc_ok = false; /* Channel order or conversion deadline lost. Inhibit until restart. */
            return 0;
        }
        code[k] = ADC1->DR;
    }
    uint32_t vref_cal = *(const uint16_t *)0x1fff75aau; /* factory at VDDA=3000 mV */
    return rail_millivolts(code[0], code[1], vref_cal);
}

void EXTI0_1_IRQHandler(void) {
    uint32_t rising = EXTI->RPR1 & 3u, falling = EXTI->FPR1 & 3u;
    EXTI->RPR1 = rising;
    EXTI->FPR1 = falling;
    uint8_t current = (uint8_t)(GPIOA->IDR & 3u);
    int step = encoder_delta(previous_ab, current, rising, falling, encoder);
    previous_ab = current;
    if (!rising && !falling) return;
#ifdef TRIACT_CLUTCH
    ++encoder_activity; /* counts out-and-back even when net quadrature is zero */
#endif
    if (!step) {
        ++invalid_edges;
    } else {
        encoder += step;
    }
}

static pod_inputs inputs(void) {
    uint32_t saved = __get_PRIMASK();
    __disable_irq();
    pod_inputs in = {.vm_mv=vm_mv, .driver_fault=(GPIOA->IDR & FAULT_PIN) != 0u,
                     .invalid_edges=invalid_edges, .encoder=encoder};
#ifdef TRIACT_CLUTCH
    in.clutch = TIM2->CNT - last_clutch_us < 2000u ? clutch_result : POD_CL_INVALID;
    in.encoder_activity = encoder_activity;
#endif
    __set_PRIMASK(saved);
    return in;
}

static void apply_outputs(enum pod_pulse pulse) {
    /* Leave DIR stable while an earlier 20 us hardware one-shot is in flight. */
    if (pulse != POD_NO_PULSE) {
        GPIOA->BSRR = (pulse == POD_PRELOAD_PULSE || pod.positive) ? DIR_PIN : (DIR_PIN << 16);
    }
    if (!pod.permit) {
        GPIOB->BRR = BRIDGE_PIN | ARM_PIN;
        TIM3->CR1 = TIM_CR1_OPM;
        TIM3->EGR = TIM_EGR_UG; /* reset CNT to zero and force STEP low */
        return;
    }
    GPIOB->BSRR = ARM_PIN;
    GPIOB->BSRR = pod.bridge_enabled ? BRIDGE_PIN : (BRIDGE_PIN << 16);
    if (pulse) {
        if (TIM3->CR1 & TIM_CR1_CEN) {
            pod_trip(&pod, POD_CLOCK);
            GPIOB->BRR = BRIDGE_PIN | ARM_PIN;
            TIM3->CR1 = TIM_CR1_OPM;
            TIM3->EGR = TIM_EGR_UG;
            return;
        }
        TIM3->CR1 = TIM_CR1_OPM | TIM_CR1_CEN; /* exactly one hardware edge */
    }
}

void SysTick_Handler(void) {
    uint32_t elapsed = (TIM2->CNT - previous_tick_us) / 1000u;
    previous_tick_us += 1000u * elapsed;
    now_ms += elapsed; /* elapsed time includes missed interrupts; never catch up pulses */
#ifdef TRIACT_CLUTCH
    uint32_t optical_at = TIM2->CNT;
    unsigned pins=(~GPIOA->IDR >> 8) & 3u; /* low means light */
    uint32_t interval=optical_at-last_clutch_us;
    clutch_result=clutch_sample(&clutch, pod.fault!=POD_HARDWARE && interval>=700u && interval<=1300u ? elapsed : 0u,pins);
    GPIOA->BSRR = (clutch.slot==1 ? 1u<<10 : 1u<<26) |
                  (clutch.slot==2 ? 1u<<11 : 1u<<27);
    last_clutch_us=optical_at;
#endif
    vm_mv = sample_vm();
    apply_outputs(pod_tick(&pod, now_ms, inputs()));
}

void USART2_IRQHandler(void) {
    uint32_t status = USART2->ISR;
    if (status & (USART_ISR_ORE | USART_ISR_FE | USART_ISR_NE | USART_ISR_PE)) {
        USART2->ICR = USART_ICR_ORECF | USART_ICR_FECF | USART_ICR_NECF | USART_ICR_PECF;
        rx_error = true;
    }
    if (status & USART_ISR_RXNE_RXFNE) {
        uint8_t byte = (uint8_t)USART2->RDR;
        uint8_t next = (uint8_t)((head + 1u) % RX_RING_SIZE);
        if (next == tail) rx_error = true;
        else { rx_ring[head] = byte; head = next; }
    }
}

static void send_reply(const uint8_t *reply) {
    GPIOB->BSRR = DE_PIN;
    wait_us(2);
    for (unsigned i = 0; i < POD_REPLY_BYTES; ++i) {
        if (!wait_set(&USART2->ISR, USART_ISR_TXE_TXFNF, true, 500)) emergency_stop();
        USART2->TDR = reply[i];
    }
    if (!wait_set(&USART2->ISR, USART_ISR_TC, true, 500)) emergency_stop();
    GPIOB->BRR = DE_PIN;
}

static void dispatch(const pod_request *request) {
    pod_state snapshot;
    /* SysTick is the only other writer of pod. Encode CRC and transmit with IRQs enabled. */
    __disable_irq();
    pod_inputs in = inputs();
    uint32_t at = now_ms;
    enum pod_status status = pod_command(&pod, request, at, in);
    apply_outputs(false);
    snapshot = pod;
    __enable_irq();
    uint8_t reply[POD_REPLY_BYTES];
    pod_reply(reply, &snapshot, request, status, at, in, uid);
    send_reply(reply);
}

int main(void) {
    __disable_irq();
    hardware_init();
    uint32_t epoch = board_new_epoch();
    adc_ok = adc_init();
    vm_mv = sample_vm();
    pod_init(&pod, epoch);
#ifdef TRIACT_CLUTCH
    pod.clutch_monitored=true;
    if ((GPIOB->IDR & (REV_PIN | (1u<<6))) != REV_PIN) pod_trip(&pod, POD_HARDWARE);
#else
    if (GPIOB->IDR & REV_PIN) pod_trip(&pod, POD_HARDWARE);
#endif
    apply_outputs(false);
    EXTI->EXTICR[0] &= ~(EXTI_EXTICR1_EXTI0 | EXTI_EXTICR1_EXTI1); /* EXTI0 and EXTI1 select GPIOA */
    EXTI->RTSR1 |= 3u;
    EXTI->FTSR1 |= 3u;
    EXTI->RPR1 = 3u; EXTI->FPR1 = 3u;
    previous_ab = (uint8_t)(GPIOA->IDR & 3u);
    EXTI->IMR1 |= 3u;
    NVIC_SetPriority(EXTI0_1_IRQn, 0);
    NVIC_SetPriority(USART2_IRQn, 1);
    NVIC_EnableIRQ(EXTI0_1_IRQn);
    NVIC_EnableIRQ(USART2_IRQn);
    previous_tick_us = TIM2->CNT;
    SysTick_Config(HSI_HZ/1000u);
    NVIC_SetPriority(SysTick_IRQn, 2);
    __enable_irq();

    pod_decoder decoder = {0};
    uint32_t last_healthy_tick = 0;
    for (;;) {
        uint32_t tick = now_ms;
        if (tick != last_healthy_tick) {
            last_healthy_tick = tick;
            IWDG->KR = 0xaaaa;
        }
        __disable_irq();
        if (rx_error) { tail = head; decoder.used = 0; rx_error = false; }
        bool available = head != tail;
        uint8_t byte = 0;
        if (available) { byte = rx_ring[tail]; tail = (uint8_t)((tail + 1u) % RX_RING_SIZE); }
        __enable_irq();
        if (available) {
            pod_request req;
            if (pod_receive(&decoder, byte, &req)) dispatch(&req);
        } else __WFI();
    }
}
